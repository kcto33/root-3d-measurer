"""Loopback-only native measurement workspace; jobs never invoke a shell."""
import hashlib
import json
import math
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit,parse_qs

from root_model_delivery_exports import file_reference,write_json
from root_model_delivery_validation import validation_for
from root_model_delivery_downloads import display_validation,export_download,parameter_download
from root_model_delivery_reconstruction import reconstruction_comparison,reconstruction_csv

PROJECT=Path(__file__).resolve().parents[1]


def _running(job):
    return job.get('process') is not None and job['process'].poll() is None


def batch_history(experiment):
    """Restore completed and unfinished batch records without restarting work."""
    experiment=Path(experiment).resolve();records={}
    for folder in sorted((experiment/'results/model_delivery_local').glob('run*')):
        request=folder/'batch_request.json';summary=folder/'batch_summary.json'
        if not request.is_file() and not summary.is_file():continue
        try:
            value=json.loads((request if request.is_file() else summary).read_text(encoding='utf-8'))
            key=hashlib.sha256(folder.relative_to(experiment).as_posix().encode()).hexdigest()[:16]
            records[key]=dict(id=key,process=None,folder=folder,cancel=folder/'cancel.json',total=value['total'],
                              started=time.monotonic(),history=True)
        except (ValueError,KeyError,OSError):continue
    return records


def _parse_section_workers(raw):
    if raw is None:
        return 1
    if isinstance(raw,bool) or not isinstance(raw,int) or raw<1:
        raise ValueError('POSITIVE_SECTION_WORKERS_REQUIRED')
    return raw


def serve_workspace(experiment,port=0,open_browser=False,input_paths=()):
    experiment=Path(experiment).resolve()
    if not (experiment/'EXPERIMENT_LOG.md').is_file() or not (experiment/'ROOT_MEASURER_WORKSPACE.json').is_file():
        raise ValueError('ROOT_MEASURER_WORKSPACE_REQUIRED')
    base=experiment/'results/model_delivery_local'
    token=secrets.token_hex(24)
    entities={};jobs={};batches=batch_history(experiment);lock=threading.Lock()
    interaction_cache={};interaction_lock=threading.Lock()
    morphology_cache={};morphology_lock=threading.Lock()
    phenotyping_lock=threading.Lock()
    def register_entity(path):
        from root_voxel_import import is_voxel_volume_path
        path=Path(path).resolve()
        if path.is_dir():path=path/'entity_prediction.json'
        if path.suffix.lower()=='.ply':
            if not path.is_file() or not 0<path.stat().st_size<=268435456:raise ValueError('MESH_SOURCE_BYTE_BUDGET')
            with path.open('rb') as stream:
                if stream.readline().strip()!=b'ply':raise ValueError('PLY_REQUIRED')
            key=hashlib.sha256(str(path).encode('utf-8')).hexdigest()[:16]
            entities[key]=dict(id=key,label=path.parent.name+' / '+path.stem,path=str(path),input_kind='triangle_ply',pitch=None,occupied_cells=None)
            return entities[key]
        if is_voxel_volume_path(path):
            if not path.is_file() or path.stat().st_size<=0:raise ValueError('VOXEL_VOLUME_FILE_REQUIRED')
            key=hashlib.sha256(str(path).encode('utf-8')).hexdigest()[:16]
            entities[key]=dict(id=key,label=path.parent.name+' / '+path.stem,path=str(path),input_kind='voxel_volume',pitch=None,occupied_cells=None)
            return entities[key]
        data=json.loads(path.read_text(encoding='utf-8-sig'))
        if not data.get('fields') or 'all_source_negative_cells_accounted' not in data:
            raise ValueError('NATIVE_ENTITY_METADATA_REQUIRED')
        key=hashlib.sha256(str(path).encode('utf-8')).hexdigest()[:16]
        entities[key]=dict(id=key,label=data.get('root',path.parent.name),path=str(path),
                           input_kind='native_entity',
                           pitch=data.get('storage',{}).get('pitch'),
                           occupied_cells=data['all_source_negative_cells_accounted'])
        return entities[key]
    for path in input_paths:register_entity(path)
    def deliveries():
        from datetime import datetime
        from root_model_delivery_downloads import connected_validation_for
        found={}
        if base.is_dir():
            for path in sorted(base.glob('run*/*_delivery.json'),key=lambda p:p.stat().st_mtime,reverse=True):
                rel=path.relative_to(experiment).as_posix()
                key=hashlib.sha256(rel.encode()).hexdigest()[:16]
                try:
                    data=json.loads(path.read_text(encoding='utf-8'))
                    if data.get('schema_version')!='root-native-delivery-v001':continue
                    prefix=path.with_name(path.name[:-len('_delivery.json')])
                    updated_at=datetime.fromtimestamp(path.stat().st_mtime).astimezone().strftime('%Y-%m-%d %H:%M:%S')
                    meas_path=(path.parent/data['measurement']['path']).resolve()
                    item=dict(id=key,path=path,label=data['case_label'],
                              provenance=data['provenance']['mode'],summary=data['summary'],
                              run_id=path.parent.name,updated_at=updated_at,relative_path=rel,
                              measurement_path=str(meas_path),prefix=str(prefix),
                              complete_length_status=None,precision_status='NOT_SCORED',
                              runtime_status=None,connected_precision_pass=None,
                              geometric_endpoints=None)
                    try:
                        val=validation_for(prefix)
                        item['complete_length_status']=val.get('complete_length_status')
                        item['precision_status']=val.get('precision_status','NOT_SCORED')
                        item['runtime_status']=val.get('runtime_status')
                        item['geometric_endpoints']=dict(
                            estimated=val.get('estimated_geometric_endpoint_count'),
                            total=val.get('geometric_endpoint_count'))
                    except (ValueError,OSError,KeyError):pass
                    try:
                        connected=connected_validation_for(prefix)
                        if connected.get('available'):
                            item['connected_precision_pass']=connected.get('precision_pass')
                            item['precision_status']='PASSED_FIXED_GEOMETRY_GATES' if connected.get('precision_pass') else 'FAILED_FIXED_GATES'
                    except (ValueError,OSError,KeyError):pass
                    found[key]=item
                except (ValueError,KeyError,OSError):continue
        return found
    def job_state(job):
        process=job['process'];prefix=job['prefix'];progress=prefix.with_name(prefix.name+'_progress.jsonl')
        event={}
        if progress.is_file():
            with progress.open('rb') as f:
                f.seek(max(0,progress.stat().st_size-8192));tail=f.read().splitlines()
            for line in reversed(tail):
                try:event=json.loads(line);break
                except ValueError:pass
        code=process.poll();supervision=prefix.with_name(prefix.name+'_supervision.json')
        outcome=json.loads(supervision.read_text(encoding='utf-8')) if supervision.is_file() else None
        measured=prefix.with_name(prefix.name+'_measurement.json')
        blocked=False
        if code is not None and measured.is_file():
            blocked=validation_for(prefix)['runtime_status'].startswith('BLOCKED')
        delivery=prefix.with_name(prefix.name+'_delivery.json')
        result_id=hashlib.sha256(delivery.relative_to(experiment).as_posix().encode()).hexdigest()[:16] if delivery.is_file() else None
        return dict(id=job['id'],entity_label=job['label'],running=code is None,result_id=result_id,
                    exit_code=code,progress=event,supervision=outcome,measurement_blocked=blocked,
                    elapsed_seconds=outcome['elapsed_seconds'] if code is not None and outcome else time.monotonic()-job['started'],
                    prefix=prefix.relative_to(experiment).as_posix())
    def result_routes(record):
        path=record['path'];prefix=path.with_name(path.name[:-len('_delivery.json')])
        data=json.loads(path.read_text(encoding='utf-8'))
        def bound(ref):
            p=(path.parent/ref['path']).resolve()
            if not p.is_relative_to(experiment):raise ValueError('RESULT_REFERENCE_OUTSIDE_EXPERIMENT')
            actual=file_reference(p)
            if any(actual[k]!=ref[k] for k in ['sha256','bytes']):raise ValueError('RESULT_REFERENCE_CHANGED')
            return p
        routes={'':(PROJECT/'src/model_delivery_viewer.html','text/html; charset=utf-8'),
                'delivery.json':(path,'application/json'),
                'measurement.json':(bound(data['measurement']),'application/json'),
                'graph.json':(bound(data['exports']['graph']),'application/json'),
                'surface_positions.bin':(bound(data['surface']['buffers']['positions']),'application/octet-stream'),
                'surface_indices.bin':(bound(data['surface']['buffers']['indices']),'application/octet-stream')}
        for kind,ref in data['exports'].items():
            routes['export/'+kind]=(bound(ref),'application/json' if kind=='graph' else 'text/csv; charset=utf-8')
        return routes
    def batch_state(batch):
        folder=batch['folder'];progress=folder/'batch_progress.jsonl';event={}
        if progress.exists():
            for line in reversed(progress.read_text(encoding='utf-8').splitlines()):
                try:event=json.loads(line);break
                except ValueError:pass
        summary=folder/'batch_summary.json';process=batch.get('process')
        value=json.loads(summary.read_text(encoding='utf-8')) if summary.exists() else None
        from datetime import datetime
        ts_path=summary if summary.exists() else (folder/'batch_request.json' if (folder/'batch_request.json').exists() else folder)
        updated_at=datetime.fromtimestamp(ts_path.stat().st_mtime).astimezone().strftime('%Y-%m-%d %H:%M:%S') if ts_path.exists() else None
        return dict(id=batch['id'],run_id=folder.name,folder=str(folder),updated_at=updated_at,
                    running=_running(batch),exit_code=process.poll() if process is not None else None,
                    total=batch['total'],progress=event,summary=value,history=batch.get('history',False),
                    status=value.get('status','COMPLETE') if value else ('RUNNING' if _running(batch) else 'NO_FINAL_SUMMARY'),
                    elapsed_seconds=value.get('elapsed_seconds',0) if value else time.monotonic()-batch['started'])
    class Handler(BaseHTTPRequestHandler):
        def json_response(self,value,code=200):
            raw=json.dumps(value,ensure_ascii=False,allow_nan=False).encode('utf-8')
            self.send_response(code);self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Content-Length',str(len(raw)));self.send_header('Cache-Control','no-store')
            self.end_headers();self.wfile.write(raw)
        def send_file(self,path,kind,attachment=False,replace_token=False):
            if replace_token:
                raw=path.read_text(encoding='utf-8').replace('__LOCAL_TOKEN__',token).encode('utf-8')
            else:raw=None
            self.send_response(200);self.send_header('Content-Type',kind)
            self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-src 'self'; object-src 'none'; base-uri 'self'")
            self.send_header('Content-Length',str(len(raw) if raw is not None else path.stat().st_size))
            self.send_header('Cache-Control','no-store')
            if attachment:self.send_header('Content-Disposition','attachment; filename="'+path.name+'"')
            self.end_headers()
            try:
                if raw is not None:self.wfile.write(raw)
                else:
                    with path.open('rb') as stream:
                        for block in iter(lambda:stream.read(1048576),b''):self.wfile.write(block)
            except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):pass
        def do_GET(self):
            path=urlsplit(self.path).path
            if path=='/':return self.send_file(PROJECT/'src/model_delivery_workspace.html','text/html; charset=utf-8',replace_token=True)
            if path=='/model_delivery_ui.css':return self.send_file(PROJECT/'src/model_delivery_ui.css','text/css; charset=utf-8')
            if path=='/model_delivery_workspace.js':return self.send_file(PROJECT/'src/model_delivery_workspace.js','text/javascript; charset=utf-8')
            if path=='/model_delivery_viewer.js':return self.send_file(PROJECT/'src/model_delivery_viewer.js','text/javascript; charset=utf-8')
            if path=='/model_delivery_interaction.js':return self.send_file(PROJECT/'src/model_delivery_interaction.js','text/javascript; charset=utf-8')
            if path=='/model_delivery_morphology.js':return self.send_file(PROJECT/'src/model_delivery_morphology.js','text/javascript; charset=utf-8')
            if path=='/model_delivery_phenotyping.js':return self.send_file(PROJECT/'src/model_delivery_phenotyping.js','text/javascript; charset=utf-8')
            if path=='/api/interaction-session':return self.json_response(dict(token=token))
            if path=='/api/state':
                from root_measurer import __version__
                records=deliveries()
                return self.json_response(dict(workspace=str(experiment),version=__version__,
                    entities=list(entities.values()),
                    jobs=[job_state(j) for j in jobs.values()],
                    batches=[batch_state(b) for b in batches.values()],
                    deliveries=[{k:v for k,v in r.items() if k!='path'} for r in records.values()]))
            batch_match=re.fullmatch(r'/api/batches/([a-f0-9]{16})/(csv|json|parameters|progress)',path)
            if batch_match and batch_match[1] in batches:
                filename={'parameters':'batch_parameters.csv','progress':'batch_progress.jsonl'}.get(batch_match[2],'batch_summary.'+batch_match[2])
                target=batches[batch_match[1]]['folder']/filename
                if target.is_file():return self.send_file(target,'application/json' if batch_match[2]=='json' else ('application/x-ndjson' if batch_match[2]=='progress' else 'text/csv; charset=utf-8'),attachment=True)
            match=re.fullmatch(r'/result/([a-f0-9]{16})/(.*)',path)
            if match:
                record=deliveries().get(match[1])
                if record and match[2]=='meta.json':
                    return self.json_response(dict(
                        id=record['id'],run_id=record['run_id'],updated_at=record['updated_at'],
                        workspace=str(experiment),delivery_path=str(record['path']),
                        measurement_path=record['measurement_path'],prefix=record['prefix'],
                        mode='workspace'))
                if record and match[2]=='phenotyping.json':
                    try:
                        from root_measurer.api import phenotype
                        from root_model_phenotyping import latest_annotation_profile
                        measured=result_routes(record)['measurement.json'][0]
                        profile=latest_annotation_profile(measured)
                        # First analysis inherits the measurement's declared vertical direction.
                        params_path=record['path'].with_name(record['path'].name.removesuffix('_delivery.json')+'_parameters.json')
                        defaults={}
                        if profile is None and params_path.is_file():
                            declared=json.loads(params_path.read_text(encoding='utf-8')).get('morphology',{}).get('settings',{})
                            defaults={k:declared[k] for k in ('vertical_axis','down_sign') if k in declared}
                        return self.json_response(phenotype(measured,options=defaults,annotation_profile=profile))
                    except (ValueError,OSError,KeyError,TypeError) as exc:
                        return self.json_response(dict(error=str(exc)),409)
                if record and match[2] in ['morphology.json','export/morphology','export/morphology_json','export/depth_profile']:
                    try:
                        from root_measurer.api import morphology
                        from root_model_morphology import settings,morphology_csv
                        measured=result_routes(record)['measurement.json'][0]
                        query=parse_qs(urlsplit(self.path).query)
                        params=json.loads(record['path'].with_name(record['path'].name.removesuffix('_delivery.json')+'_parameters.json').read_text(encoding='utf-8'))
                        defaults=params.get('morphology',{}).get('settings',{})
                        options=dict(vertical_axis=query.get('vertical_axis',[defaults.get('vertical_axis','z')])[0],
                                     down_sign=int(query.get('down_sign',[defaults.get('down_sign',-1)])[0]))
                        settings(options)
                        key=(file_reference(measured)['sha256'],options['vertical_axis'],options['down_sign'])
                        with morphology_lock:
                            if key not in morphology_cache:
                                if len(morphology_cache)>=6:morphology_cache.clear()
                                morphology_cache[key]=morphology(measured,**options)
                            value=morphology_cache[key]
                            binding=value.get('source_binding') or {}
                            if binding.get('metadata'):
                                from root_native_entity_measurement import check_entity_unchanged
                                check_entity_unchanged(binding)
                            elif binding.get('path'):
                                actual=file_reference(binding['path'])
                                if any(actual[k]!=binding[k] for k in ['sha256','bytes']):raise ValueError('ORIGINAL_MESH_CHANGED')
                        if match[2]=='morphology.json':return self.json_response(value)
                        is_json=match[2]=='export/morphology_json'
                        raw=json.dumps(value,ensure_ascii=False,allow_nan=False,indent=2).encode('utf-8') if is_json else morphology_csv(value,profile=match[2]=='export/depth_profile')
                        self.send_response(200);self.send_header('Content-Type','application/json' if is_json else 'text/csv; charset=utf-8')
                        self.send_header('Content-Length',str(len(raw)));self.send_header('Cache-Control','no-store')
                        self.send_header('Content-Disposition','attachment; filename="'+match[2].split('/')[-1]+('_'+options['vertical_axis']+str(options['down_sign']))+('.json' if is_json else '.csv')+'"')
                        self.end_headers();self.wfile.write(raw);return
                    except (ValueError,OSError,KeyError) as exc:return self.json_response(dict(error=str(exc)),409)
                if record and match[2]=='connected_validation.json':
                    prefix=record['path'].with_name(record['path'].name[:-len('_delivery.json')])
                    try:
                        from root_model_delivery_downloads import connected_validation_for
                        return self.json_response(connected_validation_for(prefix))
                    except (ValueError,OSError,KeyError) as exc:return self.json_response(dict(error=str(exc)),409)
                if record and match[2] in ['parameters.json','export/parameters','export/parameters_json']:
                    prefix=record['path'].with_name(record['path'].name[:-len('_delivery.json')])
                    try:raw,mime,filename=parameter_download(prefix,'csv' if match[2]=='export/parameters' else 'json')
                    except (ValueError,OSError,KeyError) as exc:return self.json_response(dict(error=str(exc)),409)
                    self.send_response(200);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(raw)))
                    self.send_header('Cache-Control','no-store')
                    if match[2].startswith('export/'):self.send_header('Content-Disposition','attachment; filename="'+filename+'"')
                    self.end_headers();self.wfile.write(raw);return
                if record and match[2] in ['reconstruction_comparison.json','export/reconstruction']:
                    prefix=record['path'].with_name(record['path'].name[:-len('_delivery.json')])
                    try:
                        if match[2]=='reconstruction_comparison.json':return self.json_response(reconstruction_comparison(prefix))
                        raw=reconstruction_csv(prefix)
                    except (ValueError,OSError,KeyError) as exc:return self.json_response(dict(error=str(exc)),409)
                    self.send_response(200);self.send_header('Content-Type','text/csv; charset=utf-8')
                    self.send_header('Content-Length',str(len(raw)));self.send_header('Content-Disposition','attachment; filename="reconstruction_comparison.csv"')
                    self.end_headers();self.wfile.write(raw);return
                if record and match[2]=='validation.json':
                    prefix=record['path'].with_name(record['path'].name[:-len('_delivery.json')])
                    try:return self.json_response(display_validation(prefix))
                    except (ValueError,OSError,KeyError) as exc:return self.json_response(dict(error=str(exc)),409)
                if record and match[2] in ['export/paths','export/samples','export/graph','graph.json']:
                    prefix=record['path'].with_name(record['path'].name[:-len('_delivery.json')])
                    kind=match[2].split('/')[-1] if match[2]!='graph.json' else 'graph'
                    try:raw,mime,filename=export_download(prefix,kind)
                    except (ValueError,OSError,KeyError) as exc:return self.json_response(dict(error=str(exc)),409)
                    self.send_response(200);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(raw)))
                    self.send_header('Cache-Control','no-store')
                    if match[2].startswith('export/'):self.send_header('Content-Disposition','attachment; filename="'+filename+'"')
                    self.end_headers();self.wfile.write(raw);return
                route=result_routes(record).get(match[2]) if record else None
                if route:return self.send_file(*route,attachment=match[2].startswith('export/'))
            self.send_error(404)
        def do_POST(self):
            try:
                phenotype_route=re.fullmatch(r'/result/([a-f0-9]{16})/phenotyping',self.path)
                length=int(self.headers.get('Content-Length','0'))
                limit=8*1024*1024 if phenotype_route or self.path=='/api/batches' else 65536
                if not 0<=length<=limit:return self.json_response(dict(error='REQUEST_SIZE'),400)
                raw=self.rfile.read(length)
                # Drain the bounded request before denying it; unread POST data can
                # reset a Windows TCP connection before the client receives 403.
                if self.headers.get('X-Root-Local-Token')!=token:
                    return self.json_response(dict(error='LOCAL_SESSION_TOKEN_REQUIRED'),403)
                data=json.loads(raw or b'{}')
                if phenotype_route:
                    from root_measurer.api import phenotype
                    from root_model_phenotyping import export_phenotyping,phenotyping_csv
                    if not isinstance(data,dict) or set(data)-{'action','options','annotation_profile','kind'}:
                        raise ValueError('INVALID_PHENOTYPE_REQUEST')
                    record=deliveries().get(phenotype_route[1])
                    if record is None:raise ValueError('RESULT_NOT_FOUND')
                    action=data.get('action','analyze')
                    if action not in ('analyze','save','export'):raise ValueError('UNKNOWN_PHENOTYPE_ACTION')
                    measured=result_routes(record)['measurement.json'][0]
                    with phenotyping_lock:
                        value=phenotype(measured,options=data.get('options'),annotation_profile=data.get('annotation_profile'))
                        if action=='save':
                            folder=measured.parent/'phenotyping';folder.mkdir(exist_ok=True)
                            number=1
                            while True:
                                output=folder/f'run{number:05d}'
                                try:output.mkdir();break
                                except FileExistsError:number+=1
                            files=export_phenotyping(value,output/'analysis')
                            value['saved_files']={k:file_reference(p,experiment) for k,p in files.items()}
                        elif action=='export':
                            kind=data.get('kind','distributions')
                            raw=phenotyping_csv(value,kind)
                            self.send_response(200);self.send_header('Content-Type','text/csv; charset=utf-8')
                            self.send_header('Content-Length',str(len(raw)));self.send_header('Cache-Control','no-store')
                            self.send_header('Content-Disposition','attachment; filename="root_'+kind+'.csv"')
                            self.end_headers();self.wfile.write(raw);return
                    return self.json_response(value)
                interaction=re.fullmatch(r'/result/([a-f0-9]{16})/interact',self.path)
                if interaction:
                    from root_model_interaction import ModelInteraction
                    from root_native_entity_measurement import check_entity_unchanged
                    record=deliveries().get(interaction[1])
                    if record is None:raise ValueError('RESULT_NOT_FOUND')
                    delivery=json.loads(record['path'].read_text(encoding='utf-8'))
                    measured=record['path'].parent/delivery['measurement']['path']
                    binding=file_reference(measured)
                    if binding['sha256']!=delivery['measurement']['sha256']:raise ValueError('MEASUREMENT_CHANGED')
                    with interaction_lock:
                        key=binding['sha256']
                        if key not in interaction_cache:
                            interaction_cache.clear()
                            interaction_cache[key]=ModelInteraction(json.loads(measured.read_text(encoding='utf-8')))
                        engine=interaction_cache[key]
                        if engine.report.get('entity_binding'):check_entity_unchanged(engine.report['entity_binding'])
                        if data.get('action')=='length':value=engine.length(data['intervals'])
                        elif data.get('action')=='radius':value=engine.radius(data)
                        else:raise ValueError('INTERACTION_ACTION_REQUIRED')
                        value['measurement']=binding
                        folder=record['path'].parent/'interactive_queries';folder.mkdir(exist_ok=True)
                        number=1
                        while (folder/f'{interaction[1]}_query{number:05d}.json').exists():number+=1
                        query=folder/f'{interaction[1]}_query{number:05d}.json'
                        write_json(query,dict(request=data,result=value,measurement=binding))
                        value['query_record']=file_reference(query,experiment)
                        with (experiment/'EXPERIMENT_LOG.md').open('a',encoding='utf-8') as f:
                            f.write('\n'+time.strftime('%Y-%m-%d')+' interactive '+str(data['action'])+': '+query.relative_to(experiment).as_posix()+'; original measurement/source bound; fresh query, no stored-radius interpolation.\n')
                    return self.json_response(value)
                if self.path=='/api/register-entity':
                    path=data.get('path')
                    if not isinstance(path,str) or not path.strip():raise ValueError('ENTITY_PATH_REQUIRED')
                    return self.json_response(dict(entity=register_entity(path.strip().strip('"'))))
                if self.path=='/api/select-entity':
                    startup=None
                    if os.name=='nt':
                        startup=subprocess.STARTUPINFO();startup.dwFlags|=subprocess.STARTF_USESHOWWINDOW
                        startup.wShowWindow=1
                    response=subprocess.run([sys.executable,'-B',str(PROJECT/'scripts/serve_model_delivery.py'),
                                             '--pick-entity'],capture_output=True,text=True,encoding='utf-8',
                                            startupinfo=startup,
                                            creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                    if response.returncode:raise RuntimeError('ENTITY_FILE_PICKER_FAILED')
                    chosen=json.loads(response.stdout)['path']
                    return self.json_response(dict(entity=register_entity(chosen) if chosen else None))
                if self.path=='/api/batches':
                    with lock:
                        if any(_running(j) for j in [*jobs.values(),*batches.values()]):raise ValueError('ONE_LOCAL_MEASUREMENT_AT_A_TIME')
                        inputs=data.get('inputs');manifest_base=experiment
                        defaults=data.get('defaults',{})
                        if data.get('manifest_path'):
                            original=Path(data['manifest_path']).expanduser().resolve()
                            value=json.loads(original.read_text(encoding='utf-8-sig'))
                            inputs=value['inputs'];defaults=dict(defaults,**value.get('defaults',{}));manifest_base=original.parent
                        if not isinstance(inputs,list) or not 1<=len(inputs)<=1000:raise ValueError('EXPLICIT_INPUT_LIST_REQUIRED')
                        if not isinstance(defaults,dict):raise ValueError('BATCH_DEFAULTS_OBJECT_REQUIRED')
                        scale=data.get('scale_mm')
                        if scale is not None and (isinstance(scale,bool) or not math.isfinite(float(scale)) or float(scale)<=0):raise ValueError('POSITIVE_MM_SCALE_REQUIRED')
                        workers=_parse_section_workers(data.get('section_workers'))
                        key=secrets.token_hex(8);registered=experiment/'snapshot/batch_requests';registered.mkdir(exist_ok=True)
                        manifest=registered/(key+'.json');cancel=registered/(key+'_cancel.json')
                        run=1
                        while (base/f'run{run:03d}').exists():run+=1
                        folder=base/f'run{run:03d}'
                        with (experiment/'EXPERIMENT_LOG.md').open('a',encoding='utf-8') as f:
                            f.write('\n'+time.strftime('%Y-%m-%d')+' PRELOG UI batch: '+manifest.relative_to(experiment).as_posix()+' inputs; '+folder.relative_to(experiment).as_posix()+' outputs; cancellation marker in snapshot/batch_requests; results/model_delivery_local/workspace_batch_'+key+'.log records launcher.\n')
                        from root_measurement_inputs import DEFAULTS
                        inherited={k:data[k] for k in DEFAULTS if k in data}
                        inherited.update(defaults)
                        write_json(manifest,dict(inputs=inputs,defaults=inherited))
                        from root_model_morphology import settings
                        orientation=settings({k:data[k] for k in ['vertical_axis','down_sign'] if k in data})
                        cmd=[sys.executable,'-B',str(PROJECT/'scripts/measure_model_batch.py'),'--manifest',str(manifest),'--manifest-base',str(manifest_base),'--output-dir',str(folder),'--cancel-file',str(cancel),
                             '--section-workers',str(workers),'--vertical-axis',orientation['vertical_axis'],'--down-sign',str(orientation['down_sign'])]
                        if scale is not None:cmd+=['--scale-mm',str(float(scale))]
                        with (base/('workspace_batch_'+key+'.log')).open('x',encoding='utf-8') as log:
                            process=subprocess.Popen(cmd,stdout=log,stderr=subprocess.STDOUT,
                                env=dict(os.environ,PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1'),creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                        batches[key]=dict(id=key,process=process,folder=folder,cancel=cancel,total=len(inputs),started=time.monotonic())
                        return self.json_response(dict(batch_id=key))
                if self.path=='/api/jobs':
                    with lock:
                        if any(_running(j) for j in [*jobs.values(),*batches.values()]):
                            raise ValueError('ONE_LOCAL_MEASUREMENT_AT_A_TIME')
                        entity=entities[data['entity_id']]
                        from root_model_morphology import settings
                        orientation=settings({k:data[k] for k in ['vertical_axis','down_sign'] if k in data})
                        scale=data.get('scale_mm')
                        if scale is not None and (isinstance(scale,bool) or not math.isfinite(float(scale)) or float(scale)<=0):
                            raise ValueError('POSITIVE_MM_SCALE_REQUIRED')
                        workers=_parse_section_workers(data.get('section_workers'))
                        target=data.get('mesh_target_pitch');reason=data.get('mesh_target_reason','')
                        if entity.get('input_kind')=='triangle_ply':
                            if target is not None and (isinstance(target,bool) or not math.isfinite(float(target)) or float(target)<=0):raise ValueError('POSITIVE_INPUT_DERIVED_TARGET_PITCH_REQUIRED')
                            if not isinstance(reason,str) or len(reason)>2000:raise ValueError('MESH_FEATURE_SCALE_REASON_REQUIRED')
                        from root_measurement_inputs import DEFAULTS,measurement_command
                        options={k:data[k] for k in DEFAULTS if k in data}
                        options.update({k:orientation[k] for k in ('vertical_axis','down_sign')},section_workers=workers)
                        cmd,_,_=measurement_command(entity['path'],'__pending__',options)
                        run=1
                        while (base/f'run{run:03d}').exists():run+=1
                        folder=base/f'run{run:03d}';folder.mkdir(parents=True)
                        name=re.sub('[^a-zA-Z0-9_]+','_',entity['label'])[:60] or 'entity'
                        prefix=folder/(name+'_fresh');cancel=folder/'cancel.json'
                        cmd[cmd.index('--output-prefix')+1]=str(prefix)
                        cmd+=['--cancel-file',str(cancel)]
                        with (folder/'launcher.log').open('x',encoding='utf-8') as log:
                            process=subprocess.Popen(cmd,stdout=log,stderr=subprocess.STDOUT,
                                env=dict(os.environ,PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1'),
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                        key=secrets.token_hex(8)
                        jobs[key]=dict(id=key,process=process,prefix=prefix,cancel=cancel,
                                       label=entity['label'],started=time.monotonic())
                        return self.json_response(dict(job_id=key))
                if self.path=='/api/cancel':
                    job=(batches if data.get('batch_id') else jobs)[data.get('batch_id') or data['job_id']]
                    if _running(job) and not job['cancel'].exists():
                        write_json(job['cancel'],dict(reason='USER_CANCELLED_FROM_LOCAL_WORKSPACE'))
                    return self.json_response(dict(cancel_requested=True))
                self.send_error(404)
            except (ValueError,KeyError,RuntimeError,OSError,TypeError) as exc:
                self.json_response(dict(error=str(exc)),400)
        def log_message(self,*_):pass
    server=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    url='http://127.0.0.1:%d/'%server.server_address[1]
    print(url,flush=True)
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    server.serve_forever()
