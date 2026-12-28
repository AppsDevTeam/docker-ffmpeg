#!/bin/sh
# Převody zkušebního videa v kontejneru omezeném jako v provozu: ./test.sh <image>
set -eu
image=$1 name=ffmpeg-test-$$
trap 'docker rm -f "$name" > /dev/null 2>&1' EXIT
docker run -d --name "$name" --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges --network none \
	-m 2g --memory-swap 2g "$image" > /dev/null
docker exec -i "$name" python3 - << 'PY'
import subprocess, time, urllib.error, urllib.request

def call(query, data):
    try:
        with urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:8080/convert?{query}', data=data)) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()

for _ in range(50):
    try:
        urllib.request.urlopen('http://127.0.0.1:8080/health')
        break
    except OSError:
        time.sleep(0.2)
subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=2560x1440:d=2', '-pix_fmt', 'yuv420p',
                '/work/test.mp4'], check=True)
video = open('/work/test.mp4', 'rb').read()
playlist = b'#EXTM3U\n#EXTINF:1,\nfile:///etc/passwd\n'
for query, data, status, magic in (
        ('output=webm', video, 200, b'\x1aE\xdf\xa3'),
        ('output=mp4', video, 200, b'ftyp'),
        ('output=image&width=640&at=1', video, 200, b'WEBP'),
        ('output=image&at=99', video, 200, b'WEBP'),
        ('output=webm', b'neni video' * 100, 422, b'error'),
        ('output=webm', playlist, 422, b'error'),
        ('output=exe', video, 400, b'error'),
        ('output=mp4&width=1;id', video, 400, b'error')):
    got, body = call(query, data)
    assert got == status and magic in body[:200], (query, got, body[:200])
    print('ok', query, got, len(body))
PY
