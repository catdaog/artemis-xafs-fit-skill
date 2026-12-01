"""Standard-derived S02 -> samples. Outputs remain unreviewed until scientific review."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import os
from demeter_runtime import run
from check_project import check
from feff_identity import acquisition_identity, edge_name, read_identity
from xafs_state import file_hash, locked, read_json, save_json, signature

HERE=Path(__file__).resolve().parent

def digest(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fit_weights(value):
    if isinstance(value, str):
        if not re.fullmatch(r'\s*[123](?:\s*,\s*[123])*\s*', value):
            raise ValueError('kweights accepts only 1, 2 and 3')
        value = [int(s) for s in value.split(',')]
    if type(value) is int:
        value = [value]
    if not isinstance(value, (tuple, list)) or not value or any(type(x) is not int or x not in (1, 2, 3) for x in value) or len(set(value)) != len(value):
        raise ValueError('kweights must be a nonempty, unique subset of 1, 2, 3')
    return sorted(value)


def prepare_wavelet(config):
    """Validate an explicitly enabled diagnostic before starting expensive fits."""
    requested = config.get('wavelet')
    if requested is None or requested is False:
        return None
    if requested is True:
        requested = {}
    if not isinstance(requested, dict):
        raise ValueError('wavelet must be an options object, true, or false')
    options = dict(requested)
    enabled = options.pop('enabled', True)
    if type(enabled) is not bool:
        raise ValueError('wavelet.enabled must be a boolean')
    if not enabled:
        return None
    allowed = {'method', 'kappa', 'sigma', 'kweight', 'kstep', 'rmin', 'rmax',
               'rstep', 'kmin', 'kmax', 'window', 'dk', 'memory_mb', 'max_gap_factor'}
    unknown = set(options) - allowed
    if unknown:
        raise ValueError('Unsupported pipeline wavelet options: ' + ', '.join(sorted(unknown)))
    items = [config['standard'], *config['samples']]
    for item in items:
        if not isinstance(item.get('id'), str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,70}', item['id']):
            raise ValueError('Wavelet pipeline ids require 1-71 ASCII letters, digits, underscores or hyphens')
    fit_kmin = max(float(item.get('kmin', 3.0)) for item in items)
    fit_kmax = min(float(item.get('kmax', 12.0)) for item in items)
    if options.get('kmin') is None:
        options['kmin'] = fit_kmin
    if options.get('kmax') is None:
        options['kmax'] = fit_kmax
    try:
        from exafs_wavelet import validate_options
    except ImportError as exc:
        raise RuntimeError('Wavelet analysis requires requirements-wavelet.txt in this Python environment') from exc
    options = validate_options(options)
    if (not math.isfinite(fit_kmin) or not math.isfinite(fit_kmax)
            or fit_kmin >= fit_kmax or options['kmin'] < fit_kmin
            or options['kmax'] > fit_kmax):
        raise ValueError('Wavelet comparison requires a nonempty common interval within every fit k window')
    return options


def run_wavelet(config, output, options, locations=None, destination=None):
    """Use reloaded fit exports; one common grid and normalization for the batch."""
    from exafs_wavelet import run as wavelet_run, verify_output
    spectra, residuals = [], []
    for item in [config['standard'], *config['samples']]:
        key = 'standard' if item is config['standard'] else item['id']
        folder = locations[key] if locations else output/key
        prefix = item['id']
        spectra.extend([
            {'id': prefix + '_data', 'file': str(folder/'chi_k.dat'), 'role': 'data',
             'k_column': 1, 'chi_column': 2, 'input_kweight': 0},
            {'id': prefix + '_fit', 'file': str(folder/'fit_k1.dat'), 'role': 'fit',
             'k_column': 1, 'chi_column': 3, 'input_kweight': 1},
        ])
        residuals.append({'id': prefix + '_residual', 'data': prefix + '_data',
                          'fit': prefix + '_fit'})
    destination = destination or output/'wavelet'
    wavelet_run(dict(options, spectra=spectra, residuals=residuals), destination)
    verification = verify_output(destination)
    return {'directory': str(destination), 'parameters': str(destination/'WT_parameters.json'),
            'verification': verification,
            'note': 'Diagnostic Morlet transform of actual data and fit exports; scientific review remains required.'}

def validate(config, base):
    standard=config['standard']; samples=config['samples']
    if not samples: raise ValueError('At least one sample required')
    if not standard.get('known_cn',0)>0: raise ValueError('Known crystallographic standard CN required')
    ids=set()
    for item in [standard,*samples]:
        if item['id'].casefold() in ids or not item['id'].replace('_','').replace('-','').isalnum():
            raise ValueError('Unique safe sample ids required')
        if item is not standard and item['id'].casefold() in ('standard', 'wavelet', 'revisions'):
            raise ValueError('Sample id collides with a pipeline output directory')
        ids.add(item['id'].casefold())
        item['edge'] = edge_name(item['edge'])
        item['absorber'] = str(item['absorber']).strip().capitalize()
        item['kweights'] = fit_weights(item.get('kweights', config.get('kweights', [1,2,3])))
        if (item['absorber'],item['edge']) != (standard['absorber'],standard['edge']):
            raise ValueError('S02 cannot transfer across absorber/edge')
        if not item.get('calibration_record') or not item.get('model_review'):
            raise ValueError('Calibration and structure/path review records required')
        if any('REPLACE' in str(item[k]) for k in ('calibration_record','model_review','data','feff')):
            raise ValueError('Replace template placeholders with verified inputs and records')
        for key in ('data','feff'):
            item[key]=str((base/item[key]).resolve())
            if not Path(item[key]).is_file(): raise ValueError('Missing input '+item[key])
        for key in ('paths','sigma_groups'):
            if not item.get(key): raise ValueError('Reviewed '+key+' required')
        if len(item['paths'])!=len(item['sigma_groups']): raise ValueError('Path/group count mismatch')
        if any(type(i)!=int or i<0 for i in item['paths']) or len(set(item['paths']))!=len(item['paths']):
            raise ValueError('Path indices must be unique nonnegative integers')
        if item.get('datatype','chi') not in ('chi','xmu'): raise ValueError('Unsupported datatype')
        identity = read_identity(item['feff'])
        measured = acquisition_identity(item['data'])
        for key in ('absorber', 'edge'):
            if identity[key] != item[key]:
                raise ValueError(f"{item['id']}: {key}={item[key]} conflicts with {item['feff']} ({identity[key]})")
            if key in measured and measured[key]!=item[key]:
                raise ValueError(f"{item['id']}: {key}={item[key]} conflicts with {item['data']} ({measured[key]})")
        item['feff_identity'] = identity
        item['spectrum_identity'] = measured
        item['input_sha256']={k:digest(item[k]) for k in ('data','feff')}
    return config

def fit_one(item, folder, mode, s02=None, root=None):
    folder.mkdir(parents=True)
    args=['--data',item['data'],'--feff',item['feff'],'--out',folder,'--mode',mode,
          '--sample-name',item['id'],'--datatype',item.get('datatype','chi'),
          '--paths',','.join(map(str,item['paths'])),'--sigma-groups',','.join(map(str,item['sigma_groups']))]
    weights = fit_weights(item.get('kweights', [1, 2, 3]))
    args += ['--kweights', ','.join(map(str, weights))]
    for key in ('kmin','kmax','rmin','rmax','rbkg','bkg_e0'):
        if key in item: args += ['--'+key.replace('_','-'),item[key]]
    if mode=='standard': args += ['--expected-cn',item['known_cn']]
    else:
        args += ['--s02',s02]
        if 'amplitude_groups' in item: args += ['--amplitude-groups',','.join(item['amplitude_groups'])]
    run(HERE/'demeter_first_shell_fit.pl',args,folder,root)
    audit=subprocess.run([sys.executable,str(HERE/'audit_fit_log.py'),str(folder/'fit.log'),
                          '--output',str(folder/'audit.json')],capture_output=True,text=True)
    if audit.returncode: raise RuntimeError('Fit audit failed; inspect '+str(folder/'audit.json'))
    exports={f'k{k}':folder/f'fit_k{k}.dat' for k in (1,2,3)}
    exports.update({f'r{k}_{c}':folder/f'fit_r{k}_{c}.dat' for k in (1,2,3) for c in ('mag','re','im')})
    proof=check(folder/'fit.dpj',exports,folder/'fit_parameters.tsv',root,folder)
    if proof.get('fit_kweights') != weights:
        raise ValueError(f"Reloaded DPJ reports {proof.get('fit_kweights')}; requested fit weights {weights}")
    (folder/'reload_proof.json').write_text(json.dumps(proof,indent=2),encoding='utf-8')
    result = read_json(folder/'fit_result.json')
    result.update(fit_kweights=proof['fit_kweights'], export_kweights=[1,2,3],fit_windows=proof['fit_windows'])
    save_json(folder/'fit_result.json', result)
    with (folder/'FIT_WORKFLOW.txt').open('a', encoding='utf-8') as workflow:
        workflow.write('\nAcquisition and model review\n')
        workflow.write(f"Calibration: {item['calibration_record']}\nModel: {item['model_review']}\n")
        workflow.write(f"FEFF absorber/edge: {item['absorber']} {item['edge']}\n")
        workflow.write(f"Fit weights verified by DPJ reload: {weights}\nNumerical export weights: [1, 2, 3]\n")
    return result

def fresh_stage(output, label):
    first = output/label
    if not first.exists():
        return first
    parent = output/'revisions'/label
    parent.mkdir(parents=True, exist_ok=True)
    number = 2
    while (parent/str(number)).exists():
        number += 1
    return parent/str(number)


def engine_key(root):
    installation = Path(root or os.environ.get('DEMETER_BASE') or Path.home()/'DemeterPerl')
    files = [HERE/name for name in ('fit_pipeline.py', 'demeter_first_shell_fit.pl', 'reload_project.pl',
                                    'demeter_runtime.py', 'audit_fit_log.py', 'check_project.py', 'feff_identity.py')]
    for name in ('perl/bin/perl.exe', 'perl/site/lib/Demeter.pm', 'c/bin/ifeffit.exe', 'c/bin/feffit.exe',
                 'c/bin/feff6.exe','c/bin/feff6l.exe'):
        if (installation/name).is_file():
            files.append(installation/name)
    return signature([str(installation.resolve()), *[file_hash(p) for p in files]])


def stage_files(folder):
    names = ['fit.dpj', 'fit_result.json', 'fit_parameters.tsv', 'fit_statistics.tsv', 'reload_proof.json',
             'audit.json', 'fit.log', 'FIT_WORKFLOW.txt', 'chi_k.dat']
    for weight in (1, 2, 3):
        names.append(f'fit_k{weight}.dat')
        names.extend(f'fit_r{weight}_{part}.dat' for part in ('re', 'im', 'mag'))
    if not all((folder/n).is_file() for n in names):
        return {}
    return {n: file_hash(folder/n) for n in names}


def execute(config, output, root=None, resume=False):
    output = Path(output).resolve()
    wavelet_options = prepare_wavelet(config)
    if resume:
        if not (output/'checkpoints.json').is_file():
            raise ValueError('No resumable checkpoints in this directory; start a new output')
    else:
        if output.exists():
            raise ValueError('Choose a new output directory or pass --resume')
        output.mkdir(parents=True)
    with locked(output):
        return _execute_locked(config, output, root, resume, wavelet_options)


def _execute_locked(config, output, root, resume, wavelet_options):
    checkpoint = output/'checkpoints.json'
    stages = read_json(checkpoint) if resume else {}
    save_json(checkpoint, stages)
    save_json(output/'resolved_config.json', config)
    state = {'status':'running', 'samples':[], 'errors':{}, 'stages':{}, 'total_fits':1+len(config['samples'])}
    engine = engine_key(root)
    locations = {}

    def progress(label, status):
        state['stages'][label] = status
        save_json(output/'pipeline_result.json', state)
        print(f'[{sum(v in ("finished","reused","failed") for v in state["stages"].values())}/{state["total_fits"]}] {label}: {status}', file=sys.stderr, flush=True)

    def stage(item, label, mode, dependency=None, s02=None):
        key = signature([engine, item, dependency, s02])
        old = stages.get(label, {})
        if old.get('key') == key:
            folder = output/old['directory']
            evidence = old.get('files', {})
            if 'reload_proof.json' in evidence and 'fit.dpj' in evidence and stage_files(folder) == evidence:
                locations[label] = folder
                state.setdefault('directories', {})[label] = str(folder)
                progress(label, 'reused')
                return read_json(folder/'fit_result.json'), key
        folder = fresh_stage(output, label)
        locations[label] = folder
        state.setdefault('directories', {})[label] = str(folder)
        progress(label, 'running')
        if mode == 'standard':
            result = fit_one(item, folder, mode, root=root)
        else:
            result = fit_one(item, folder, mode, s02, root)
        stages[label] = {'key':key, 'directory':str(folder.relative_to(output)), 'files':stage_files(folder)}
        save_json(checkpoint, stages)
        progress(label, 'finished')
        return result, key

    try:
        std, std_key = stage(config['standard'], 'standard', 'standard')
        s02,error=std['s02'],std['s02_error']
        limits=config.get('s02_bounds',[0.6,1.1])
        if not (math.isfinite(s02) and error is not None and math.isfinite(error) and error>=0
                and limits[0]<=s02<=limits[1] and error/s02<=config.get('max_s02_relative_error',0.3)):
            raise ValueError('Standard S02 failed bounds/uncertainty gate; no samples fitted')
        state['standard']=std
        sample_keys = []
        for item in config['samples']:
            label = item['id']
            try:
                fitted, key = stage(item, label, 'sample', std_key, s02)
            except Exception as exc:
                state['errors'][label] = str(exc)
                progress(label, 'failed')
                continue
            sample_keys.append(key)
            fitted['standard_s02_error']=error
            fitted['cn_uncertainty_note']='Fit CN errors conditional on fixed S02; standard uncertainty reported separately.'
            state['samples'].append(fitted)
        if state['errors']:
            raise RuntimeError('Some samples failed; correct their inputs and resume: '+', '.join(state['errors']))
        if wavelet_options is not None:
            from exafs_wavelet import verify_output
            key = signature([file_hash(HERE/'exafs_wavelet.py'), std_key, sample_keys, wavelet_options])
            old = stages.get('wavelet', {})
            if old.get('key') == key:
                try:
                    previous = old['result']
                    verify_output(Path(previous['directory']))
                    state['wavelet'] = previous
                except (ValueError, OSError, KeyError):
                    pass
            if 'wavelet' not in state:
                state['wavelet'] = run_wavelet(config, output, wavelet_options, locations, fresh_stage(output,'wavelet'))
                stages['wavelet'] = {'key':key, 'result':state['wavelet']}
                save_json(checkpoint, stages)
        state['status']='review_required'
        state['next']='Inspect residuals, correlations, window sensitivity and chemical plausibility before marking accepted and building nine-file delivery.'
    except Exception as exc:
        state.update(status='failed',error=str(exc))
        if 'standard' not in state:
            state['errors']['standard'] = str(exc)
            state['stages']['standard'] = 'failed'
            for item in config['samples']:
                if 'id' in item:
                    state['stages'][item['id']] = 'blocked_by_standard'
        raise
    finally:
        state['directories'] = {label:str(folder) for label,folder in locations.items()}
        save_json(output/'pipeline_result.json', state)
    return state

if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('config',type=Path);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--demeter-root'); p.add_argument('--resume', action='store_true'); a=p.parse_args()
    cfg=validate(json.loads(a.config.read_text(encoding='utf-8-sig')),a.config.resolve().parent)
    print(json.dumps(execute(cfg,a.output.resolve(),a.demeter_root,a.resume),indent=2))
