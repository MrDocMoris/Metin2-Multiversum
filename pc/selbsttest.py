"""Selbsttest für den Build auf Windows: öffnet ein Fenster namens „METIN2 Testfenster“,
startet den Viewer-Server und prüft, ob das Fenster gefunden und als Bild geliefert wird."""
import json, os, threading, time, tkinter as tk, urllib.request, urllib.error, sys, io
import faulthandler
faulthandler.dump_traceback_later(150, exit=True)  # hängt etwas, nach 150 s abbrechen und zeigen wo
sys.argv.append('--ohne-fenster')
import metin2_viewer as v
from PIL import Image

root = tk.Tk(); root.title('METIN2 Testfenster'); root.geometry('800x600+50+50')
c = tk.Canvas(root, width=800, height=600, bg='#c03020'); c.pack()
c.create_rectangle(100, 100, 400, 300, fill='#f2c75c'); c.create_text(400, 450, text='Metin2 Test', fill='white', font=('Arial', 40))
ergebnis = {}

def test():
    try:
        time.sleep(2)
        threading.Thread(target=v.run_server, daemon=True).start()
        time.sleep(1)
        base = f'http://127.0.0.1:{v.CFG["port"]}'
        h = json.load(urllib.request.urlopen(base + '/hallo', timeout=20))
        assert h['app'] == 'Metin2-Viewer', h
        try:
            urllib.request.urlopen(base + '/clients?code=falsch', timeout=20); raise SystemExit('Falscher Code wurde akzeptiert!')
        except urllib.error.HTTPError as e:
            assert e.code == 403
        print('Teste Clients …', flush=True)
        cl = json.load(urllib.request.urlopen(base + '/clients?code=' + v.CFG['code'], timeout=20))['clients']
        print('Clients:', cl)
        assert cl, 'Testfenster nicht gefunden'
        data = urllib.request.urlopen(f'{base}/bild/{cl[0]["id"]}?w=640&code={v.CFG["code"]}', timeout=20).read()
        img = Image.open(io.BytesIO(data)); print('Bild:', img.size, img.format)
        px = img.convert('RGB').resize((8, 6)).getpixel((1, 5)); print('Farbe unten links:', px)
        assert img.format == 'JPEG' and img.width == 640, 'Bild falsch'
        assert px[0] > 120 and px[1] < 100, 'Bild ist nicht das Testfenster (rot erwartet)'
        # Zugang von unterwegs (über Cloudflare): nur mit langem Schlüssel
        print('Teste Fernzugang …', flush=True)
        fz = json.load(urllib.request.urlopen(base + '/fernzugang?code=' + v.CFG['code'], timeout=20))
        assert fz['schluessel'] == v.CFG['schluessel']
        def req(path, hdr):
            r = urllib.request.Request(base + path, headers=hdr)
            try: return urllib.request.urlopen(r, timeout=20).status
            except urllib.error.HTTPError as e: return e.code
        assert req('/clients?code=' + v.CFG['code'], {'Cf-Ray': 'x', 'Cf-Connecting-Ip': '1.2.3.4'}) == 403, 'Code darf von unterwegs nicht reichen'
        assert req('/clients?key=' + v.CFG['schluessel'], {'Cf-Ray': 'x', 'Cf-Connecting-Ip': '1.2.3.4'}) == 200
        assert req('/fernzugang?key=' + v.CFG['schluessel'], {'Cf-Ray': 'x', 'Cf-Connecting-Ip': '1.2.3.4'}) == 403
        codes = [req('/clients?key=falsch', {'Cf-Ray': 'x', 'Cf-Connecting-Ip': '5.6.7.8'}) for _ in range(9)]
        assert codes[-1] == 429, codes
        assert req('/clients?key=' + v.CFG['schluessel'], {'Cf-Ray': 'x', 'Cf-Connecting-Ip': '5.6.7.8'}) == 429
        print('Fernzugang: ok', flush=True)
        # verdeckt: anderes Fenster drüberlegen
        fertig = threading.Event()
        def decken():  # Tk nur im Haupt-Thread anfassen
            top = tk.Toplevel(root); top.geometry('800x600+50+50'); top.configure(bg='#00ff00'); top.lift(); top.update(); fertig.set()
        root.after(0, decken); fertig.wait(10); time.sleep(1)
        v._cache.clear()
        data = urllib.request.urlopen(f'{base}/bild/{cl[0]["id"]}?w=640&code={v.CFG["code"]}', timeout=20).read()
        px = Image.open(io.BytesIO(data)).convert('RGB').resize((8, 6)).getpixel((1, 5)); print('Verdeckt, Farbe:', px)
        ergebnis['verdeckt_ok'] = px[0] > 120 and px[1] < 100
        ergebnis['ok'] = True
    except BaseException as e:
        import traceback; traceback.print_exc(); ergebnis['fehler'] = str(e)
    finally:
        root.after(0, root.destroy)

threading.Thread(target=test, daemon=True).start()
root.mainloop()
print('Ergebnis:', ergebnis)
if not ergebnis.get('ok'):
    sys.exit(1)
print('Verdeckte Fenster:', 'werden aufgenommen' if ergebnis.get('verdeckt_ok') else 'nur sichtbar (Notlösung Bildschirmfoto)')
