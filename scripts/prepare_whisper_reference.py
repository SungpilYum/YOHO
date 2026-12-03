"""Fetch a checked public Korean test clip for GPU/CPU accuracy comparisons."""
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

root = Path(__file__).resolve().parents[1] / 'samples'
root.mkdir(exist_ok=True)
params = urlencode(dict(dataset='kresnik/zeroth_korean', config='default', split='test', offset=0, length=1))
with urlopen('https://datasets-server.huggingface.co/rows?' + params, timeout=60) as response:
    row = json.load(response)['rows'][0]['row']
if row['id'] != '105_003_0029':
    raise RuntimeError('Public Korean benchmark row has changed.')
with urlopen(row['audio'][0]['src'], timeout=60) as response:
    audio = response.read()
if sha256(audio).hexdigest() != '6ac8a4f86f5ebc3c8d8470b30e1b8f95237255eb539bd4bf6325fc2b8cfb5c3b':
    raise RuntimeError('Public Korean benchmark checksum does not match.')
(root / 'korean-reference.flac').write_bytes(audio)
(root / 'korean-reference.txt').write_text(row['text'] + '\n', encoding='utf-8')
