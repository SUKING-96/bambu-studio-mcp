"""Immutable user-reported local trials; no promotion to universal settings."""
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import uuid
from .projects import ProjectFiles
from .slices import inspect_slice

ID = re.compile(r'[0-9]{8}T[0-9]{6}Z-[a-f0-9]{32}')
CONTEXT_FIELDS={'printer_model','nozzle_diameter','plate','materials','purpose','feeder_mapping','plate_clear','environment'}


class TrialStore:
    def __init__(self, root):
        self.root=Path(root).absolute()

    def _safe(self):
        if any(p.is_symlink() or p.is_junction() for p in [self.root,*self.root.parents]):
            raise ValueError('trial directory must not contain filesystem links')

    def record(self, project, sliced, outcome, context, observations, measurements=None):
        self._safe()
        if outcome not in {'success','partial','failed','cancelled'}: raise ValueError('invalid trial outcome')
        if not isinstance(context,dict) or set(context)-CONTEXT_FIELDS:
            raise ValueError('context contains unsupported fields')
        if any(not context.get(k) for k in ['printer_model','nozzle_diameter','plate','materials']):
            raise ValueError('trial requires actual printer, nozzle, plate and material context')
        if not isinstance(observations,str) or not 1<=len(observations.strip())<=4000:
            raise ValueError('observations must contain 1..4000 characters')
        measurements=measurements or {}
        if not isinstance(measurements,dict) or len(measurements)>32 or any(
                not isinstance(k,str) or not 1<=len(k)<=80 or type(v) not in {int,float} or not math.isfinite(v)
                for k,v in measurements.items()):
            raise ValueError('measurements must contain at most 32 named finite numbers with units in the names')
        path=ProjectFiles._source(project)
        slice_report=inspect_slice(sliced,layer_limit=1)
        if not slice_report['contains_sliced_toolpath']: raise ValueError('trial requires a recognized sliced toolpath')
        moment=datetime.now(timezone.utc)
        ident=moment.strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex
        item={'id':ident,'recorded_at':moment.isoformat(),'project_path':str(path),
            'project_sha256':ProjectFiles._hash(path),'slice_path':slice_report['path'],'slice_sha256':slice_report['sha256'],
            'outcome':outcome,'context':context,'observations':observations.strip(),'measurements':measurements,
            'evidence':'user_reported_physical_trial','hardware_observation_automated':False,
            'general_preset_validated':False,'experience_status':'reported_trial_for_this_context_only'}
        raw=json.dumps(item,ensure_ascii=False,indent=2,allow_nan=False).encode('utf8')
        if len(raw)>32000: raise ValueError('trial record exceeds 32 KiB')
        self.root.mkdir(parents=True,exist_ok=True)
        self._safe()
        destination=self.root/(ident+'.json')
        with destination.open('xb') as stream: stream.write(raw)
        return {'id':ident,'path':str(destination),'evidence':item['evidence'],'general_preset_validated':False}

    def read(self, ident):
        self._safe()
        if not isinstance(ident,str) or not ID.fullmatch(ident): raise ValueError('invalid trial id')
        path=self.root/(ident+'.json')
        if path.is_symlink() or path.is_junction() or path.stat().st_size>32000: raise ValueError('unsafe or oversized trial')
        item=json.loads(path.read_text(encoding='utf8'))
        if not isinstance(item,dict) or item.get('id')!=ident: raise ValueError('invalid trial record')
        return item

    def list(self, query='', limit=20):
        self._safe()
        if not isinstance(query,str) or len(query)>200 or type(limit) is not int or not 1<=limit<=50:
            raise ValueError('query <=200 chars; limit 1..50')
        candidates=sorted(self.root.glob('*.json'),reverse=True) if self.root.exists() else []
        if len(candidates)>10000: raise ValueError('trial inventory exceeds 10000 entries')
        records=[]
        for path in candidates:
            if not ID.fullmatch(path.stem): continue
            item=self.read(path.stem)
            if query.casefold() not in json.dumps(item,ensure_ascii=False).casefold(): continue
            records.append(item)
            if len(records)>limit: break
        return {'records':records[:limit],'has_more':len(records)>limit,
                'evidence':'user_reported_trials_not_universal_or_automatically_replayed_settings'}
