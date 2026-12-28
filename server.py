#!/usr/bin/env python3
"""Převod videa jako služba vedle aplikace: aplikace pošle video a dostane hotový soubor.

  POST /convert?output=webm|mp4|image[&width=1920][&height=1080][&at=4]   tělo = video, odpověď = výsledek
  GET  /health

Parametry ffmpegu jsou jen tady, volající vybírá výstup a největší rozměr. Vstup je cizí soubor: ffmpeg čte jen
ten (žádné playlisty ani síť), má časový limit a převádí se po jednom, další požadavky čekají.
"""
import json
import os
import re
import select
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

PORT = int(os.environ.get('PORT', '8080'))
WORK_DIR = os.environ.get('WORK_DIR', '/work')
MAX_INPUT = int(os.environ.get('MAX_INPUT_MB', '1024')) << 20
TIMEOUT = int(os.environ.get('TIMEOUT', '1800'))
THREADS = os.environ.get('THREADS', '4')
MAX_SIZE = 3840
FORMATS = 'mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpegts'

FIT = ("scale='min({width},iw)':'min({height},ih)':force_original_aspect_ratio=decrease:flags=lanczos,"
       'scale=trunc(iw/2)*2:trunc(ih/2)*2')
VIDEO = ['-an', '-sn', '-dn', '-map_metadata', '-1', '-fpsmax', '30', '-vf', FIT + ',format=yuv420p', '-threads', THREADS]
OUTPUTS = {
    'webm': ('video/webm', [*VIDEO, '-c:v', 'libvpx-vp9', '-crf', '33', '-b:v', '0', '-row-mt', '1', '-deadline', 'good',
                            '-cpu-used', '4', '-f', 'webm']),
    'mp4': ('video/mp4', [*VIDEO, '-c:v', 'libx264', '-crf', '24', '-preset', 'slow', '-profile:v', 'high',
                          '-movflags', '+faststart', '-f', 'mp4']),
    'image': ('image/webp', ['-map_metadata', '-1', '-frames:v', '1', '-vf', FIT, '-c:v', 'libwebp', '-quality', '80', '-f', 'webp']),
}
busy = threading.Lock()


class BadRequest(Exception):
    pass


class Failed(Exception):
    """Převod se nepovedl (poškozený soubor, není to video) - opakovat ho nemá smysl."""


class Killed(Exception):
    """Převod ukončil systém (limit paměti kontejneru) - za video nemůže, jde zopakovat."""


class Gone(Exception):
    pass


def parameters(query):
    values = {k: v[-1] for k, v in parse_qs(query).items()}
    output = values.pop('output', '')
    if output not in OUTPUTS:
        raise BadRequest(f'output musí být {", ".join(OUTPUTS)}')
    numbers = {'width': 1920, 'height': 1080, 'at': 0}
    for key, value in values.items():
        if key not in numbers or not re.fullmatch(r'\d{1,5}', value):
            raise BadRequest(f'neplatný parametr {key}')
        numbers[key] = int(value)
    if not (2 <= numbers['width'] <= MAX_SIZE and 2 <= numbers['height'] <= MAX_SIZE):
        raise BadRequest(f'width a height 2 až {MAX_SIZE}')
    return output, numbers


def empty(path):
    """WebP bez snímku má jen hlavičku kontejneru."""
    return not os.path.exists(path) or os.path.getsize(path) < 64


def disconnected(connection):
    try:
        return bool(select.select([connection], [], [], 0)[0]) and not connection.recv(1, socket.MSG_PEEK)
    except OSError:
        return True


def ffmpeg(source, target, output, numbers, connection):
    seek = ['-ss', str(numbers['at'])] if numbers['at'] else []
    options = [o.format(**numbers) for o in OUTPUTS[output][1]]
    command = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-y', *seek,
               '-protocol_whitelist', 'file', '-format_whitelist', FORMATS, '-i', source, *options, target]
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors,
                                   preexec_fn=lambda: os.nice(10))
        deadline = time.monotonic() + TIMEOUT
        try:
            while process.poll() is None:
                if time.monotonic() > deadline:
                    raise Failed(f'převod trval déle než {TIMEOUT} s')
                if disconnected(connection):
                    raise Gone
                time.sleep(0.2)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        errors.seek(0)
        message = errors.read()[-4000:].decode('utf-8', 'replace').replace(source, 'video').strip()
    if process.returncode == -signal.SIGKILL:
        raise Killed('ffmpeg ukončil systém, nejspíš došla paměť kontejneru')
    if process.returncode != 0:
        raise Failed(message or f'ffmpeg skončil kódem {process.returncode}')


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    timeout = 60

    def answer(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def do_GET(self):
        self.answer(200, {'status': 'ok'}) if urlsplit(self.path).path == '/health' else self.answer(404, {'error': 'nenalezeno'})

    def do_POST(self):
        url = urlsplit(self.path)
        if url.path != '/convert':
            return self.answer(404, {'error': 'nenalezeno'})
        started = time.monotonic()
        directory = tempfile.mkdtemp(dir=WORK_DIR)
        try:
            # parametry až po přijetí těla: odpověď uprostřed nahrávání by volající viděl jako přerušené spojení
            size = self.receive(os.path.join(directory, 'input'))
            output, numbers = parameters(url.query)
            with busy:
                if disconnected(self.connection):
                    raise Gone
                target = os.path.join(directory, 'output')
                ffmpeg(os.path.join(directory, 'input'), target, output, numbers, self.connection)
                # za koncem kratšího videa ffmpeg nic nevyrobí a chybu nehlásí - pak platí začátek
                if numbers['at'] and empty(target):
                    ffmpeg(os.path.join(directory, 'input'), target, output, {**numbers, 'at': 0}, self.connection)
            if empty(target):
                raise Failed('video nemá žádný snímek')
            self.send_response(200)
            self.send_header('Content-Type', OUTPUTS[output][0])
            self.send_header('Content-Length', str(os.path.getsize(target)))
            self.end_headers()
            with open(target, 'rb') as f:
                shutil.copyfileobj(f, self.wfile, 1 << 20)
            print(f'{output} {numbers["width"]}x{numbers["height"]}: {size} B -> {os.path.getsize(target)} B '
                  f'za {time.monotonic() - started:.1f} s', flush=True)
        except BadRequest as e:
            self.answer(400, {'error': str(e)})
        except Failed as e:
            print(f'převod selhal: {e}', flush=True)
            self.answer(422, {'error': str(e)})
        except Killed as e:
            print(f'převod selhal: {e}', flush=True)
            self.answer(503, {'error': str(e)})
        except (Gone, ConnectionError, TimeoutError):
            print('klient se odpojil', flush=True)
            self.close_connection = True
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def receive(self, path):
        length = self.headers.get('Content-Length', '')
        if not length.isdigit() or int(length) == 0:
            raise BadRequest('chybí Content-Length nebo tělo')
        if int(length) > MAX_INPUT:
            raise BadRequest(f'video je větší než {MAX_INPUT >> 20} MB')
        remaining = int(length)
        with open(path, 'wb') as f:
            while remaining:
                chunk = self.rfile.read(min(remaining, 1 << 20))
                if not chunk:
                    raise ConnectionError
                f.write(chunk)
                remaining -= len(chunk)
        return int(length)

    def log_message(self, *args):
        pass


if __name__ == '__main__':
    # zbytky po násilně ukončeném převodu
    for name in os.listdir(WORK_DIR):
        shutil.rmtree(os.path.join(WORK_DIR, name), ignore_errors=True)
    ThreadingHTTPServer(('', PORT), Handler).serve_forever()
