
import json, sys, time, threading, struct, zlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs
MODE = sys.argv[1] if len(sys.argv) > 1 else 'ok'
def png(w=64, h=64):
    raw = b''.join(b'\x00' + b'\x80\x80\x80' * w for _ in range(h))
    def ch(t, d): return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    return b'\x89PNG\r\n\x1a\n' + ch(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + ch(b'IDAT', zlib.compress(raw)) + ch(b'IEND', b'')
HIST = {}; SEEN = []
MODELS = {
 'UNETLoader': {'input': {'required': {'unet_name': [['z_image_turbo_bf16.safetensors', 'flux-2-klein-4b.safetensors']]}}},
 'CLIPLoader': {'input': {'required': {'clip_name': [['qwen_3_4b_fp8_mixed.safetensors', 'qwen_3_4b_fp4_flux2.safetensors']]}}},
 'VAELoader': {'input': {'required': {'vae_name': [['ae.safetensors', 'flux2-vae.safetensors']]}}},
}
for n in ['CLIPTextEncode','ConditioningZeroOut','EmptySD3LatentImage','ModelSamplingAuraFlow','KSampler','VAEDecode','SaveImage','EmptyFlux2LatentImage','RandomNoise','KSamplerSelect','Flux2Scheduler','CFGGuider','SamplerCustomAdvanced']:
    MODELS[n] = {'input': {'required': {}}}
if MODE == 'missing_node': del MODELS['Flux2Scheduler']
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, body, ctype='application/json'):
        self.send_response(code); self.send_header('Content-Type', ctype); self.end_headers(); self.wfile.write(body if isinstance(body, bytes) else json.dumps(body).encode())
    def do_GET(self):
        u = urlparse(self.path)
        if u.path == '/system_stats': return self._send(200, {'system': {}})
        if u.path == '/object_info': return self._send(200, MODELS)
        if u.path.startswith('/history/'):
            pid = u.path.split('/')[-1]; return self._send(200, {pid: HIST[pid]} if pid in HIST else {})
        if u.path == '/view': return self._send(200, png(), 'image/png')
        if u.path == '/seen': return self._send(200, SEEN)
        self._send(404, {})
    def do_POST(self):
        n = int(self.headers['Content-Length']); g = json.loads(self.rfile.read(n))['prompt']
        pid = 'p%d' % len(SEEN); SEEN.append(g)
        node = [v for v in g.values() if v['class_type'] == 'SaveImage'][0]
        HIST[pid] = {'status': {'status_str': 'success', 'completed': True}, 'outputs': {'x': {'images': [{'filename': 'f.png', 'subfolder': '', 'type': 'output'}]}}}
        self._send(200, {'prompt_id': pid})
HTTPServer(('127.0.0.1', 8188), H).serve_forever()
