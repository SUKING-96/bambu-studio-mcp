"""Read-only workflow evidence; never an authorization or print controller."""
import math
from pathlib import Path
from .saved import MissingScopeError
from .slices import inspect_slice

CONTEXT_KEYS = {'printer_model':'printer_model','nozzle_diameter':'nozzle_diameter',
                'plate':'curr_bed_type','materials':'filament_settings_id'}
REQUIRED_CONTEXT = [*CONTEXT_KEYS,'purpose','feeder_mapping','plate_clear']


def equivalent(first, second):
    if isinstance(first,list) or isinstance(second,list):
        a=first if isinstance(first,list) else [first]
        b=second if isinstance(second,list) else [second]
        return len(a)==len(b) and all(equivalent(x,y) for x,y in zip(a,b))
    try:
        a,b=float(first),float(second)
        return math.isfinite(a) and math.isfinite(b) and math.isclose(a,b,rel_tol=1e-9,abs_tol=1e-9)
    except (TypeError,ValueError):
        return type(first) is type(second) and first==second


def _verify_slice_version(files, source, report):
    path=Path(report['path'])
    try:
        unchanged=Path(source).resolve()==path and files._hash(path)==report['sha256']
    except OSError:
        unchanged=False
    if not unchanged:
        raise ValueError('slice changed during workflow review; re-read export')
    return path


def review_workflow(files, baseline, project, sliced, updates, scope='global', object_id=None, part_id=None, context=None):
    context = context or {}
    if not isinstance(context,dict): raise ValueError('context must be an object')
    validation=files.validate_updates(baseline,updates,scope,object_id,part_id)
    if not validation['valid']:
        return {'validation':validation,'print_ready':False,'physical_verified':False,'checks':{},
                'issues':['proposed_updates_invalid']}
    delta=files.compare(baseline,project)
    saved=files.effective(project,object_id,part_id,list(updates))
    expected_scope='part' if scope=='modifier' else scope
    requested=[{'key':key,'expected':value,'saved':saved['settings'].get(key),
        'value_matches':key in saved['settings'] and equivalent(value,saved['settings'][key]),
        'scope_matches':saved['origins'].get(key,{}).get('scope')==expected_scope}
        for key,value in updates.items()]
    unexpected=[c for c in delta['changes'] if not (
        (c['scope']==expected_scope and c['object_id']==object_id and c['part_id']==part_id and c['key'] in updates)
        or (c['scope']=='global' and c['key']=='different_settings_to_system'))]
    slice_report=inspect_slice(sliced,layer_limit=5)
    slice_path=_verify_slice_version(files,sliced,slice_report)
    slice_settings, missing_slice_values = {}, list(updates)
    if slice_path.suffix.casefold()=='.3mf':
        if object_id is not None:
            files.structure(slice_path)  # Validate the complete tree; displayed lists may be truncated.
        if slice_report['saved_settings']:
            try:
                slice_saved=files.effective(slice_path,object_id,part_id,list(updates))
            except MissingScopeError:
                pass
            else:
                slice_settings=slice_saved['settings']
                missing_slice_values=[k for k in updates if k not in slice_settings]
    slice_match=(all(equivalent(v,slice_settings[k]) for k,v in updates.items()) if not missing_slice_values else None)
    global_saved=files.inspect(project,list(CONTEXT_KEYS.values()))['settings']
    mismatches=[key for key,setting in CONTEXT_KEYS.items()
        if key in context and setting in global_saved and not equivalent(context[key],global_saved[setting])]
    missing_context=[key for key in REQUIRED_CONTEXT if key not in context or context[key] is None or context[key]=='' or context[key]==[]]
    checks={'saved_requested_values_match':all(r['value_matches'] for r in requested),
        'saved_requested_scopes_match':all(r['scope_matches'] for r in requested),
        'geometry_unchanged':delta['geometry_unchanged'],
        'slice_has_toolpath':slice_report['contains_sliced_toolpath'],
        'slice_integrity_checks_pass':not slice_report['issues'] and all(not p['issues'] for p in slice_report['plates']),
        'slice_requested_values_match':slice_match,
        'no_unrequested_saved_changes':not unexpected and not delta['changes_truncated']}
    issues=[k for k,v in checks.items() if v is False]
    if missing_slice_values: issues.append('slice_requested_values_unavailable')
    if mismatches: issues.append('declared_context_differs_from_saved_project')
    if saved['unresolved_scopes']: issues.append('unresolved_spatial_or_layer_scopes')
    if context.get('plate_clear') is False: issues.append('plate_reported_not_clear')
    slice_context_mismatches=[key for key in CONTEXT_KEYS.values() if key in global_saved and key in slice_report['saved_settings']
        and not equivalent(global_saved[key],slice_report['saved_settings'][key])]
    if slice_context_mismatches: issues.append('slice_device_material_settings_differ_from_project')
    if files._hash(files._source(baseline))!=delta['source_sha256'] or files._hash(files._source(project))!=delta['target_sha256']:
        raise ValueError('project changed during workflow review; re-read saved files')
    _verify_slice_version(files,sliced,slice_report)
    return {'checks':checks,'requested_parameters':requested,'validation':validation,
        'comparison':delta,'unexpected_changes':unexpected,'saved_scope':saved,
        'slice':slice_report,'slice_missing_requested_keys':missing_slice_values,
        'missing_context':missing_context,'context_mismatches':mismatches,
        'slice_context_mismatches':slice_context_mismatches,
        'context_is_caller_reported':True,'issues':issues,
        'project_sha256':delta['target_sha256'],'slice_sha256':slice_report['sha256'],
        'slice_geometry_link_verified':False,'native_reopen_verified_by_this_tool':False,
        'print_ready':False,'physical_verified':False,
        'next_steps':['inspect native preview and all slice warnings',
                      'verify current target device, feeder mapping and empty plate before device action',
                      'record actual outcome against these exact file hashes after printing'],
        'evidence':'saved_file_checks_only_not_a_print_permission_or_native_execution_receipt'}
