#!/usr/bin/env python3
"""kstudio_comfy.py: run text-to-image jobs on the local ComfyUI API (127.0.0.1:8188) for models that
generate.ps1 does not know (Z-Image-Turbo, FLUX.2 klein 4B). Standard library only.
Needs your own ComfyUI. The image tests talk to tests/fake_comfy.py instead.

  python kstudio_comfy.py --jobs ab-jobs.json --out <folder> [--check-only] [--prefix ab]

jobs file: {"models": {"<name>": {...}}, "jobs": [{"model": "<name>", "name": "...", "prompt": "...", "seed": 1, "w": 1024, "h": 1024}]}
model kinds:
  zimage_turbo : unet, clip, vae, steps (8), shift (3)
  flux2_klein  : unet, clip, vae, steps (4)   (distilled 4B: cfg 1, euler)
Output files: <out>/<model>__<name>__s<seed>.png. Starts ComfyUI with start_comfyui.bat only if it is not already up,
and stops it afterwards only if this script started it. Never touches RENDERING.lock (the calling .ps1 owns it).
"""
import argparse, json, os, shutil, subprocess, sys, time, urllib.request, urllib.error, uuid

API = 'http://127.0.0.1:8188'

def log(*a): print(*a, flush=True)

def get(path, timeout=10):
    with urllib.request.urlopen(API + path, timeout=timeout) as r: return json.loads(r.read().decode())

def post(path, obj):
    req = urllib.request.Request(API + path, data=json.dumps(obj).encode(), headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=30) as r: return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise SystemExit('ComfyUI rejected the workflow (%s): %s' % (e.code, e.read().decode()[:1500]))

def up():
    try: get('/system_stats', 3); return True
    except Exception: return False

def graph(kind, m, prompt, seed, w, h, prefix):
    if kind == 'zimage_turbo':
        return {
            '1': {'class_type': 'UNETLoader', 'inputs': {'unet_name': m['unet'], 'weight_dtype': 'default'}},
            '2': {'class_type': 'CLIPLoader', 'inputs': {'clip_name': m['clip'], 'type': 'lumina2', 'device': 'default'}},
            '3': {'class_type': 'VAELoader', 'inputs': {'vae_name': m['vae']}},
            '4': {'class_type': 'CLIPTextEncode', 'inputs': {'text': prompt, 'clip': ['2', 0]}},
            '5': {'class_type': 'ConditioningZeroOut', 'inputs': {'conditioning': ['4', 0]}},
            '6': {'class_type': 'EmptySD3LatentImage', 'inputs': {'width': w, 'height': h, 'batch_size': 1}},
            '7': {'class_type': 'ModelSamplingAuraFlow', 'inputs': {'shift': m.get('shift', 3), 'model': ['1', 0]}},
            '8': {'class_type': 'KSampler', 'inputs': {'seed': seed, 'steps': m.get('steps', 8), 'cfg': 1, 'sampler_name': 'res_multistep', 'scheduler': 'simple', 'denoise': 1,
                                                     'model': ['7', 0], 'positive': ['4', 0], 'negative': ['5', 0], 'latent_image': ['6', 0]}},
            '9': {'class_type': 'VAEDecode', 'inputs': {'samples': ['8', 0], 'vae': ['3', 0]}},
            '10': {'class_type': 'SaveImage', 'inputs': {'filename_prefix': prefix, 'images': ['9', 0]}},
        }
    if kind == 'flux2_klein':
        return {
            '1': {'class_type': 'UNETLoader', 'inputs': {'unet_name': m['unet'], 'weight_dtype': 'default'}},
            '2': {'class_type': 'CLIPLoader', 'inputs': {'clip_name': m['clip'], 'type': 'flux2', 'device': 'default'}},
            '3': {'class_type': 'VAELoader', 'inputs': {'vae_name': m['vae']}},
            '4': {'class_type': 'CLIPTextEncode', 'inputs': {'text': prompt, 'clip': ['2', 0]}},
            '5': {'class_type': 'ConditioningZeroOut', 'inputs': {'conditioning': ['4', 0]}},
            '6': {'class_type': 'EmptyFlux2LatentImage', 'inputs': {'width': w, 'height': h, 'batch_size': 1}},
            '7': {'class_type': 'RandomNoise', 'inputs': {'noise_seed': seed}},
            '8': {'class_type': 'KSamplerSelect', 'inputs': {'sampler_name': 'euler'}},
            '9': {'class_type': 'Flux2Scheduler', 'inputs': {'steps': m.get('steps', 4), 'width': w, 'height': h}},
            '10': {'class_type': 'CFGGuider', 'inputs': {'cfg': 1, 'model': ['1', 0], 'positive': ['4', 0], 'negative': ['5', 0]}},
            '11': {'class_type': 'SamplerCustomAdvanced', 'inputs': {'noise': ['7', 0], 'guider': ['10', 0], 'sampler': ['8', 0], 'sigmas': ['9', 0], 'latent_image': ['6', 0]}},
            '12': {'class_type': 'VAEDecode', 'inputs': {'samples': ['11', 0], 'vae': ['3', 0]}},
            '13': {'class_type': 'SaveImage', 'inputs': {'filename_prefix': prefix, 'images': ['12', 0]}},
        }
    raise SystemExit('unknown model kind %r' % kind)

NEEDED = {'zimage_turbo': ['UNETLoader', 'CLIPLoader', 'VAELoader', 'CLIPTextEncode', 'ConditioningZeroOut', 'EmptySD3LatentImage', 'ModelSamplingAuraFlow', 'KSampler', 'VAEDecode', 'SaveImage'],
          'flux2_klein': ['UNETLoader', 'CLIPLoader', 'VAELoader', 'CLIPTextEncode', 'ConditioningZeroOut', 'EmptyFlux2LatentImage', 'RandomNoise', 'KSamplerSelect', 'Flux2Scheduler', 'CFGGuider', 'SamplerCustomAdvanced', 'VAEDecode', 'SaveImage']}

def preflight(spec):
    """checks node types exist and the weight files are visible to ComfyUI. Returns list of problems."""
    probs = []
    info = get('/object_info')
    for name, m in spec['models'].items():
        for n in NEEDED[m['kind']]:
            if n not in info: probs.append('%s: ComfyUI has no node %s (update ComfyUI?)' % (name, n))
        for node, field, key in (('UNETLoader', 'unet_name', 'unet'), ('CLIPLoader', 'clip_name', 'clip'), ('VAELoader', 'vae_name', 'vae')):
            try:
                opts = info[node]['input']['required'][field][0]
                if m[key] not in opts: probs.append('%s: %s not found in ComfyUI %s list (have: %s)' % (name, m[key], field, ', '.join(map(str, opts))[:300]))
            except Exception: pass
    return probs

def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--jobs', required=True); ap.add_argument('--out', required=True)
    ap.add_argument('--prefix', default='kstudio'); ap.add_argument('--check-only', action='store_true'); ap.add_argument('--timeout', type=int, default=900)
    ap.add_argument('--start-bat', default=os.environ.get('KSTUDIO_START_COMFY') or os.path.join('.', 'scripts', 'start_comfyui.bat'))
    ap.add_argument('--comfy-dir', default=os.environ.get('KSTUDIO_COMFY') or os.path.join('.', 'ComfyUI'))
    a = ap.parse_args()
    spec = json.load(open(a.jobs, encoding='utf-8'))
    started = False
    if not up():
        if a.check_only: log('ComfyUI is not running; --check-only does not start it'); return 2
        if os.name == 'nt' and os.path.exists(a.start_bat):
            log('starting ComfyUI'); subprocess.Popen(['cmd', '/c', a.start_bat], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); started = True
            for _ in range(90):
                time.sleep(2)
                if up(): break
        if not up(): log('ComfyUI did not come up on 127.0.0.1:8188'); return 2
    probs = preflight(spec)
    if probs:
        for p in probs: log('PREFLIGHT FAIL:', p)
        return 3
    log('preflight OK:', ', '.join(spec['models']))
    if a.check_only: return 0
    os.makedirs(a.out, exist_ok=True)
    fails = 0
    try:
        for j in spec['jobs']:
            m = spec['models'][j['model']]
            tag = '%s__%s__s%s' % (j['model'], j['name'], j['seed'])
            g = graph(m['kind'], m, j['prompt'], int(j['seed']), int(j.get('w', 1024)), int(j.get('h', 1024)), a.prefix + '/' + tag)
            t0 = time.time()
            pid = post('/prompt', {'prompt': g, 'client_id': uuid.uuid4().hex})['prompt_id']
            img = None
            while time.time() - t0 < a.timeout:
                time.sleep(2)
                h = get('/history/' + pid)
                if pid in h:
                    st = h[pid].get('status', {})
                    if st.get('status_str') == 'error': log('ERROR', tag, json.dumps(st)[:600]); break
                    for o in h[pid].get('outputs', {}).values():
                        for im in o.get('images', []): img = im
                    break
            if not img: fails += 1; log('FAILED', tag); continue
            q = urllib.parse.urlencode({'filename': img['filename'], 'subfolder': img.get('subfolder', ''), 'type': img.get('type', 'output')})
            with urllib.request.urlopen(API + '/view?' + q, timeout=60) as r: data = r.read()
            dst = os.path.join(a.out, tag + '.png'); open(dst, 'wb').write(data)
            log('wrote', dst, '%.1fs' % (time.time() - t0))
    finally:
        if started and os.name == 'nt':
            log('stopping the ComfyUI this script started')
            root = str(a.comfy_dir).replace("'", "''")
            subprocess.run(['powershell', '-NoProfile', '-Command', "Get-Process python -ErrorAction SilentlyContinue | ? { $_.Path -like '%s*' } | Stop-Process" % root], capture_output=True)
    log('done, %d failed' % fails)
    return 1 if fails else 0

import urllib.parse
if __name__ == '__main__': sys.exit(main())
