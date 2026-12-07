"""Metin2-Viewer – zeigt deine Metin2-Client-Fenster in der App Metin2-Multiversum.

Nur Zuschauen: Das Programm nimmt ausschließlich das Bild der Metin2-Fenster auf
(wie OBS oder Discord beim Streamen). Es liest keinen Speicher des Spiels,
drückt keine Tasten und verändert nichts am Client.

Läuft auf Windows 10/11. Die App verbindet sich im WLAN mit Adresse + Code.
"""
import io, json, os, secrets, socket, sys, threading, time, traceback
from collections import OrderedDict
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

VERSION = '1.1'
PORT = 8765
APPDIR = os.path.join(os.environ.get('APPDATA', os.path.expanduser('~')), 'Metin2-Viewer')
CFG_FILE = os.path.join(APPDIR, 'einstellungen.json')

IS_WIN = sys.platform == 'win32'
if IS_WIN:
    import ctypes
    from ctypes import wintypes
    import win32gui, win32ui, win32con, win32process
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # echte Pixel, auch bei 125 % Skalierung
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
from PIL import Image

# ---------------- Einstellungen ----------------
def load_cfg():
    os.makedirs(APPDIR, exist_ok=True)
    try:
        with open(CFG_FILE, encoding='utf-8') as f:
            c = json.load(f)
    except Exception:
        c = {}
    c.setdefault('code', f'{secrets.randbelow(1000000):06d}')
    c.setdefault('schluessel', secrets.token_urlsafe(24))  # langer Schlüssel für den Zugriff von unterwegs
    c.setdefault('port', PORT)
    c.setdefault('quality', 65)
    c.setdefault('maxwidth', 1280)
    c.setdefault('match', ['metin2', 'metin 2'])
    with open(CFG_FILE, 'w', encoding='utf-8') as f:
        json.dump(c, f, indent=1)
    return c

CFG = load_cfg()


def local_ips():
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('10.255.255.255', 1))
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if not ip.startswith('127.'):
                ips.add(ip)
    except Exception:
        pass
    return sorted(ips) or ['127.0.0.1']


# ---------------- Fenster finden ----------------
def exe_name(hwnd):
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ''
        buf = ctypes.create_unicode_buffer(520)
        size = wintypes.DWORD(520)
        ok = ctypes.windll.kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
        ctypes.windll.kernel32.CloseHandle(h)
        return os.path.basename(buf.value).lower() if ok else ''
    except Exception:
        return ''


def find_clients():
    """Alle sichtbaren Hauptfenster, deren Titel oder Programm nach Metin2 aussieht."""
    if not IS_WIN:
        return []
    found = []
    match = [m.lower() for m in CFG['match']]

    def cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd) or win32gui.GetParent(hwnd):
            return True
        title = win32gui.GetWindowText(hwnd)
        exe = exe_name(hwnd)
        if any(m in title.lower() for m in match) or 'metin2' in exe:
            if 'metin2-viewer' in title.lower() or exe.startswith('metin2-viewer'):
                return True
            l, t, r, b = win32gui.GetClientRect(hwnd)
            if r - l >= 200 and b - t >= 150:
                found.append({'id': int(hwnd), 'title': title or exe, 'exe': exe, 'w': r - l, 'h': b - t,
                              'min': bool(win32gui.IsIconic(hwnd))})
        return True
    win32gui.EnumWindows(cb, None)
    found.sort(key=lambda x: x['id'])
    for i, f in enumerate(found):
        f['nr'] = i + 1
    return found


# ---------------- Aufnahme ----------------
def grab_printwindow(hwnd):
    """Fensterinhalt per PrintWindow – klappt auch, wenn das Fenster verdeckt ist."""
    l, t, r, b = win32gui.GetClientRect(hwnd)
    w, h = r - l, b - t
    if w <= 0 or h <= 0:
        return None
    hdc = win32gui.GetWindowDC(hwnd)
    src = win32ui.CreateDCFromHandle(hdc)
    mem = src.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(src, w, h)
    mem.SelectObject(bmp)
    ok = ctypes.windll.user32.PrintWindow(hwnd, mem.GetSafeHdc(), 3)  # PW_CLIENTONLY | PW_RENDERFULLCONTENT
    img = None
    if ok:
        info = bmp.GetInfo()
        data = bmp.GetBitmapBits(True)
        img = Image.frombuffer('RGB', (info['bmWidth'], info['bmHeight']), data, 'raw', 'BGRX', 0, 1)
    win32gui.DeleteObject(bmp.GetHandle())
    mem.DeleteDC()
    src.DeleteDC()
    win32gui.ReleaseDC(hwnd, hdc)
    return img


def grab_screen(hwnd):
    """Notlösung: den Bildschirmbereich des Fensters abfotografieren (nur wenn es sichtbar ist)."""
    from PIL import ImageGrab
    l, t, r, b = win32gui.GetClientRect(hwnd)
    x, y = win32gui.ClientToScreen(hwnd, (0, 0))
    return ImageGrab.grab(bbox=(x, y, x + r - l, y + b - t), all_screens=True)


def is_black(img):
    small = img.resize((32, 18))
    return max(sum(px) for px in small.getdata()) < 30


_cache = OrderedDict()  # bounded JPEG cache
_lock = threading.Lock()


def frame(hwnd, width=None, qual=None):
    now = time.monotonic()
    with _lock:
        c = _cache.get((hwnd, width, qual))
        if c and now - c[0] < 0.15:
            _cache.move_to_end((hwnd, width, qual))
            return c[1]
    if not win32gui.IsWindow(hwnd):
        return None
    if win32gui.IsIconic(hwnd):
        img = Image.new('RGB', (640, 360), (20, 14, 10))
        try:
            from PIL import ImageDraw
            ImageDraw.Draw(img).text((200, 170), 'Fenster ist minimiert', fill=(230, 190, 90))
        except Exception:
            pass
    else:
        img = None
        try:
            img = grab_printwindow(hwnd)
        except Exception:
            img = None
        if img is None or is_black(img):
            try:
                img = grab_screen(hwnd)
            except Exception:
                pass
        if img is None:
            return None
    mw = min(width or CFG['maxwidth'], CFG['maxwidth'])
    if img.width > mw:
        img = img.resize((mw, round(img.height * mw / img.width)), Image.BILINEAR)
    buf = io.BytesIO()
    qq = max(25, min(90, qual)) if qual else (CFG['quality'] if (width or 9999) > 500 else 55)
    img.save(buf, 'JPEG', quality=qq, optimize=False)
    data = buf.getvalue()
    with _lock:
        _cache[(hwnd, width, qual)] = (now, data)
        _cache.move_to_end((hwnd, width, qual))
        while len(_cache) > 32:
            _cache.popitem(last=False)
    return data


# ---------------- Webserver für die App ----------------
STATS = {'requests': 0, 'last': 0, 'clients': 0, 'remote': 0}
FAILS = {}  # IP -> [Zeitpunkte falscher Versuche]


def save_cfg():
    with open(CFG_FILE, 'w', encoding='utf-8') as f:
        json.dump(CFG, f, indent=1)


class Handler(BaseHTTPRequestHandler):
    server_version = 'Metin2-Viewer/' + VERSION

    def log_message(self, *a):
        pass

    def _cors(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Headers', 'X-Code, X-Key')
        self.send_header('Cache-Control', 'no-store')

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def _send(self, code, body, ctype='application/json'):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self._cors()
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        code = self.headers.get('X-Code') or (q.get('code') or [''])[0]
        key = self.headers.get('X-Key') or (q.get('key') or [''])[0]
        # Über Cloudflare (von unterwegs)? Dann setzt Cloudflare diese Kopfzeilen.
        remote = bool(self.headers.get('Cf-Connecting-Ip') or self.headers.get('Cf-Ray'))
        ip = self.headers.get('Cf-Connecting-Ip') or self.client_address[0]
        if u.path == '/hallo':
            return self._send(200, {'app': 'Metin2-Viewer', 'version': VERSION, 'name': socket.gethostname(), 'remote': remote})
        now = time.time()
        fails = [t for t in FAILS.get(ip, []) if now - t < 900]
        FAILS[ip] = fails
        if len(fails) >= 8:
            return self._send(429, {'fehler': 'Zu viele falsche Versuche – 15 Minuten gesperrt'})
        ok = secrets.compare_digest(key.encode('utf-8'), CFG['schluessel'].encode('utf-8')) or (not remote and secrets.compare_digest(code.encode('utf-8'), CFG['code'].encode('utf-8')))
        if not ok:
            fails.append(now)
            time.sleep(0.5)  # Raten erschweren
            return self._send(403, {'fehler': 'Falscher Schlüssel' if remote else 'Falscher Code'})
        STATS['requests'] += 1
        STATS['last'] = now
        if remote:
            STATS['remote'] = now
        try:
            if u.path == '/fernzugang':  # nur im Heimnetz: Schlüssel für unterwegs an die App geben
                if remote:
                    return self._send(403, {'fehler': 'Nur im Heimnetz'})
                return self._send(200, {'schluessel': CFG['schluessel'], 'port': CFG['port']})
            if u.path == '/clients':
                cl = find_clients()
                STATS['clients'] = len(cl)
                return self._send(200, {'name': socket.gethostname(), 'clients': cl})
            if u.path.startswith('/bild/'):
                hwnd = int(u.path.split('/')[2])
                if not any(c['id'] == hwnd for c in find_clients()):
                    return self._send(404, {'fehler': 'Client nicht gefunden'})
                w = int((q.get('w') or ['0'])[0]) or None
                qual = int((q.get('q') or ['0'])[0]) or None
                if (w is not None and w < 1) or (qual is not None and not 1 <= qual <= 100):
                    return self._send(400, {'fehler': 'Ungültige Bildparameter'})
                data = frame(hwnd, w, qual)
                if not data:
                    return self._send(404, {'fehler': 'Kein Bild'})
                return self._send(200, data, 'image/jpeg')
        except ValueError:
            return self._send(400, {'fehler': 'Ungültige Anfrage'})
        except Exception:
            traceback.print_exc()
            return self._send(500, {'fehler': 'Interner Fehler'})
        return self._send(404, {'fehler': 'Unbekannt'})


def run_server():
    srv = ThreadingHTTPServer(('0.0.0.0', CFG['port']), Handler)
    srv.daemon_threads = True
    srv.serve_forever()


# ---------------- Kleines Fenster mit Adresse & Code ----------------
def run_gui():
    import tkinter as tk
    root = tk.Tk()
    root.title('Metin2-Viewer')
    root.configure(bg='#140d08')
    root.resizable(False, False)
    gold, txt, mute = '#f2c75c', '#f2e4c4', '#b39d7a'
    tk.Label(root, text='Metin2-Viewer', font=('Segoe UI', 18, 'bold'), fg=gold, bg='#140d08').pack(padx=24, pady=(18, 2))
    tk.Label(root, text='In der App: Werkzeuge → 📺 Clients → Verbinden', font=('Segoe UI', 10), fg=mute, bg='#140d08').pack()
    box = tk.Frame(root, bg='#2c1e13', highlightbackground='#6e4e26', highlightthickness=1)
    box.pack(padx=24, pady=14, fill='x')
    ips = local_ips()
    tk.Label(box, text='Adresse', font=('Segoe UI', 10), fg=mute, bg='#2c1e13').pack(anchor='w', padx=14, pady=(10, 0))
    tk.Label(box, text='\n'.join(f'{ip}:{CFG["port"]}' for ip in ips), font=('Consolas', 16, 'bold'), fg=txt, bg='#2c1e13', justify='left').pack(anchor='w', padx=14)
    tk.Label(box, text='Code', font=('Segoe UI', 10), fg=mute, bg='#2c1e13').pack(anchor='w', padx=14, pady=(8, 0))
    tk.Label(box, text=CFG['code'], font=('Consolas', 26, 'bold'), fg=gold, bg='#2c1e13').pack(anchor='w', padx=14, pady=(0, 10))
    status = tk.Label(root, text='', font=('Segoe UI', 10), fg=txt, bg='#140d08', justify='left')
    status.pack(padx=24, anchor='w')

    def neuer_code():
        CFG['code'] = f'{secrets.randbelow(1000000):06d}'
        save_cfg()
        root.destroy()
        run_gui()

    def neuer_schluessel():
        CFG['schluessel'] = secrets.token_urlsafe(24)
        save_cfg()
        status.config(text='🔑 Neuer Schlüssel – in der App einmal im WLAN neu verbinden')
    btns = tk.Frame(root, bg='#140d08')
    btns.pack(pady=(10, 4))
    tk.Button(btns, text='Neuen Code erzeugen', command=neuer_code, bg='#2c1e13', fg=txt, relief='flat', activebackground='#3c2a1a').pack(side='left', padx=4)
    tk.Button(btns, text='Zugang von unterwegs sperren', command=neuer_schluessel, bg='#2c1e13', fg=txt, relief='flat', activebackground='#3c2a1a').pack(side='left', padx=4)
    tk.Label(root, text='Nur Zuschauen – das Programm nimmt nur das Bild der Metin2-Fenster auf.\nFenster schließen beendet den Viewer.', font=('Segoe UI', 9), fg=mute, bg='#140d08').pack(padx=24, pady=(4, 16))

    def tick():
        try:
            cl = find_clients()
            seen = time.time() - STATS['last'] < 10
            status.config(text=f'🎮 {len(cl)} Metin2-Client{"s" if len(cl) != 1 else ""} gefunden' + ('' if not cl else ': ' + ', '.join(f'#{c["nr"]}' + (' (minimiert)' if c['min'] else '') for c in cl)) +
                          ('\n📱 App schaut gerade zu' + (' (von unterwegs)' if time.time() - STATS['remote'] < 10 else ' (im WLAN)') if seen else '\n📱 Warte auf die App …'))
        except Exception as e:
            status.config(text='Fehler: ' + str(e))
        root.after(2000, tick)
    tick()
    root.mainloop()


def main():
    if not IS_WIN:
        print('Der Metin2-Viewer läuft nur unter Windows.')
    threading.Thread(target=run_server, daemon=True).start()
    if '--ohne-fenster' in sys.argv or not IS_WIN:
        print(f'Metin2-Viewer läuft auf Port {CFG["port"]}, Code {CFG["code"]}, Adressen: {", ".join(local_ips())}')
        while True:
            time.sleep(3600)
    run_gui()


if __name__ == '__main__':
    main()
