import os
import re
import sys
import csv
import html
import json
import time
import shutil
import ctypes
import socket
import ipaddress
import platform
import threading
import subprocess
import webbrowser
from concurrent.futures import ThreadPoolExecutor

import requests as req_lib
from flask import Flask, jsonify, request, send_from_directory, abort

import icmp
from tray import TrayController

try:
    from waitress import serve as waitress_serve
    _HAS_WAITRESS = True
except Exception:
    _HAS_WAITRESS = False

# Forza la configurazione dell'output solo se esiste
if sys.stdout and hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass

APP_VERSION = "1.3.5"
APP_PORT = 8888
APP_HOST = "127.0.0.1"
CHART_GEN_INTERVAL = 300  # secondi — rigenera l'HTML statico al massimo ogni 5 minuti

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

if getattr(sys, 'frozen', False):
    USER_DATA_DIR = os.path.dirname(sys.executable)
else:
    USER_DATA_DIR = BASE_DIR


def resource_path(relative_path):
    """Restituisce il percorso assoluto di una risorsa (compatibile con PyInstaller _MEIPASS)."""
    if hasattr(sys, '_MEIPASS'):
        return os.path.join(sys._MEIPASS, relative_path)
    return os.path.join(BASE_DIR, relative_path)


def safe_print(msg):
    """Stampa e flussha solo se sys.stdout non è None (evita crash in modalità hidden)."""
    if sys.stdout is not None:
        try:
            print(msg)
            sys.stdout.flush()
        except Exception:
            pass


def hide_console():
    """Nasconde la console principale all'avvio su Windows quando compilato (e non worker)."""
    if platform.system().lower() == 'windows' and getattr(sys, 'frozen', False):
        if "--worker" not in sys.argv:
            try:
                kernel32 = ctypes.WinDLL('kernel32')
                user32 = ctypes.WinDLL('user32')
                h_wnd = kernel32.GetConsoleWindow()
                if h_wnd:
                    user32.ShowWindow(h_wnd, 0)  # 0 = SW_HIDE
            except Exception:
                pass


app = Flask(__name__)

HTML_DIR = resource_path("html")
JS_DIR = resource_path("js")
CSS_DIR = resource_path("css")
ICO_PATH = resource_path("app_main.ico")

LOGS_DIR = os.path.join(USER_DATA_DIR, "logs")
CONFIG_DIR = os.path.join(USER_DATA_DIR, "config")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")

os.makedirs(LOGS_DIR, exist_ok=True)
os.makedirs(CONFIG_DIR, exist_ok=True)

DEFAULT_CONFIG = {
    "intervalSeconds": 5,
    "enableTxtLog": True,
    "enableCsvLog": True,
    "enableChartHtml": True,
    "enableNotifications": True,
    "autoStart": False,
    "monitoring_running": False,
    "targets": [
        {"Name": "Google", "Type": "Web", "Url": "https://www.google.it"},
        {"Name": "CloudFlare", "Type": "Web", "Url": "https://1.1.1.1"},
        {"Name": "Local Router", "Type": "Ping", "Url": "192.168.1.1"}
    ]
}

config_lock = threading.Lock()
state_lock = threading.Lock()
monitoring_stop_event = threading.Event()
monitoring_active = False
monitoring_thread = None
worker_process = None
tray_controller = None
_last_chart_gen = 0.0
_last_notified_diagnosis = None
last_cycle_snapshot = {
    "timestamp": None,
    "diagnosis": None,
    "targets": {}
}

DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def _normalize_config(raw):
    """Normalizza e applica valori di default sicuri alla configurazione."""
    cfg = dict(DEFAULT_CONFIG)
    if isinstance(raw, dict):
        for key in (
            "intervalSeconds", "enableTxtLog", "enableCsvLog",
            "enableChartHtml", "enableNotifications", "autoStart",
            "monitoring_running", "targets"
        ):
            if key in raw:
                cfg[key] = raw[key]

    try:
        interval = int(cfg.get("intervalSeconds", 5))
    except (TypeError, ValueError):
        interval = 5
    cfg["intervalSeconds"] = max(1, interval)

    for bkey in ("enableTxtLog", "enableCsvLog", "enableChartHtml", "enableNotifications", "autoStart", "monitoring_running"):
        cfg[bkey] = bool(cfg.get(bkey, DEFAULT_CONFIG[bkey]))

    clean_targets = []
    raw_targets = cfg.get("targets")
    if isinstance(raw_targets, list):
        for t in raw_targets:
            if not isinstance(t, dict):
                continue
            name = str(t.get("Name", "")).strip()
            t_type = str(t.get("Type", "Web")).strip()
            t_type = "Ping" if t_type.lower() == "ping" else "Web"
            url = str(t.get("Url", "")).strip()
            if name and url:
                clean_targets.append({"Name": name, "Type": t_type, "Url": url})
    cfg["targets"] = clean_targets
    return cfg


def _write_config_unlocked(cfg):
    """Scrive atomicamente config.json (da chiamare sotto config_lock)."""
    tmp_path = CONFIG_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=4, ensure_ascii=False)
    os.replace(tmp_path, CONFIG_PATH)


def load_config_safe():
    """Legge la configurazione in modo thread-safe, creando/riparando il file se necessario."""
    with config_lock:
        if not os.path.exists(CONFIG_PATH):
            cfg = _normalize_config(DEFAULT_CONFIG)
            _write_config_unlocked(cfg)
            return cfg
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                raw = json.load(f)
            return _normalize_config(raw)
        except Exception as e:
            safe_print(f"[!] Config non valido ({e}), ripristino valori predefiniti.")
            cfg = _normalize_config(DEFAULT_CONFIG)
            _write_config_unlocked(cfg)
            return cfg


def save_config_safe(cfg):
    """Salva la configurazione normalizzata in modo thread-safe e atomico."""
    normalized = _normalize_config(cfg)
    with config_lock:
        _write_config_unlocked(normalized)
    return normalized


def update_config_status(running):
    """Aggiorna il solo flag monitoring_running nel config."""
    try:
        with config_lock:
            if os.path.exists(CONFIG_PATH):
                try:
                    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                        cfg = _normalize_config(json.load(f))
                except Exception:
                    cfg = _normalize_config(DEFAULT_CONFIG)
            else:
                cfg = _normalize_config(DEFAULT_CONFIG)
            cfg["monitoring_running"] = bool(running)
            _write_config_unlocked(cfg)
    except Exception as e:
        safe_print(f"Errore update_config_status: {e}")


def is_local_target(target):
    """Determina se un target punta a una risorsa di rete locale/privata."""
    host = icmp.extract_host(target.get("Url", "")).lower()
    if host in ("localhost",) or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        return False


def check_target(target):
    """Ping ICMP nativo per target Ping, HTTP GET (solo headers) per target Web."""
    target_type = str(target.get('Type', 'Ping')).strip().upper()
    raw_url = str(target.get('Url', '')).strip()

    if target_type == 'WEB':
        if not raw_url.lower().startswith(('http://', 'https://')):
            return ("CONNECTION FAILED", "N/A")
        start = time.perf_counter()
        try:
            headers = {
                "User-Agent": f"LinkSentinelPro/{APP_VERSION}",
                "Connection": "close"
            }
            with req_lib.get(raw_url, timeout=5, allow_redirects=True, stream=True, headers=headers) as r:
                latency = max(1, round((time.perf_counter() - start) * 1000))
                if r.status_code < 400:
                    return ("UPLINK OK", latency)
                return ("CONNECTION FAILED", "N/A")
        except Exception:
            return ("CONNECTION FAILED", "N/A")

    return icmp.ping_host(raw_url, timeout_ms=1000)


def get_banner(with_colors=True):
    current_date = time.strftime("%Y-%m-%d %H:%M:%S")
    c1 = "\033[94m" if with_colors else ""
    c2 = "\033[93m" if with_colors else ""
    reset = "\033[0m" if with_colors else ""
    return f"""
=================================================
{c1}LINK.SENTINEL.PRO. {APP_VERSION}{reset}
Internet Uplink Logger with Live Chart

Author: {c2}DraftmanCorp.{reset}
Credit: Gemini & Chartjs
Date: {current_date}
=================================================
"""


def _refresh_static_chart_for_today(config):
    """Rigenera il file Report_YYYY-MM-DD.html se CSV e Chart HTML sono abilitati."""
    if not (config.get("enableCsvLog") and config.get("enableChartHtml")):
        return
    today = time.strftime("%Y-%m-%d")
    csv_file = os.path.join(LOGS_DIR, f"Log_data_{today}.csv")
    if os.path.exists(csv_file):
        html_report_file = os.path.join(LOGS_DIR, f"Report_{today}.html")
        generate_static_chart(csv_file, html_report_file)


def _sync_tray_for_diagnosis(diagnosis, config, failed_names):
    """Aggiorna colore/tooltip della Tray Icon ed invia notifica balloon sui cambi di stato."""
    global _last_notified_diagnosis
    if tray_controller is None:
        return

    if diagnosis == "ALL_OK":
        tray_controller.update_status("ok", f"LinkSentinel Pro v{APP_VERSION} — Running (Rete OK)")
        if (
            config.get("enableNotifications", True)
            and _last_notified_diagnosis is not None
            and _last_notified_diagnosis != "ALL_OK"
        ):
            tray_controller.notify(
                "LinkSentinel Pro — Connessione ripristinata",
                "Tutti i target sono tornati online.",
                level="info"
            )
    else:
        tray_state = "down" if diagnosis == "TOTAL_DOWN" else "warn"
        tray_controller.update_status(tray_state, f"LinkSentinel Pro v{APP_VERSION} — Alert: {diagnosis}")
        if config.get("enableNotifications", True) and diagnosis != _last_notified_diagnosis:
            names_txt = ", ".join(failed_names[:4]) if failed_names else "target"
            tray_controller.notify(
                f"LinkSentinel Pro — {diagnosis}",
                f"Target non raggiungibili: {names_txt}",
                level="error" if diagnosis == "TOTAL_DOWN" else "warn"
            )

    _last_notified_diagnosis = diagnosis


def monitoring_loop(is_console=False):
    global monitoring_active, _last_chart_gen, last_cycle_snapshot, _last_notified_diagnosis
    monitoring_active = True
    _last_notified_diagnosis = None
    last_config = load_config_safe()

    if is_console:
        safe_print(get_banner(with_colors=True))
        safe_print("[*] Monitoraggio console avviato (ICMP Nativo + Parallelo). Chiudi dalla Dashboard o con Ctrl+C.\n")

    try:
        while monitoring_active and (is_console or not monitoring_stop_event.is_set()):
            try:
                config = load_config_safe()
                last_config = config

                if not monitoring_active or not config.get("monitoring_running", False):
                    break

                targets = config.get("targets", [])
                today = time.strftime("%Y-%m-%d")
                ts_full = time.strftime("%Y-%m-%d %H:%M:%S")
                ts_short = time.strftime("%H:%M:%S")

                if targets:
                    with ThreadPoolExecutor(max_workers=max(1, len(targets))) as executor:
                        ping_results = list(executor.map(check_target, targets))

                    statuses = {targets[i]['Name']: ping_results[i][0] for i in range(len(targets))}
                    all_down = all("FAILED" in s for s in statuses.values())
                    any_down = any("FAILED" in s for s in statuses.values())

                    local_targets = [t['Name'] for t in targets if is_local_target(t)]
                    remote_targets = [t['Name'] for t in targets if not is_local_target(t)]
                    local_down = any("FAILED" in statuses[n] for n in local_targets) if local_targets else False
                    remote_down = any("FAILED" in statuses[n] for n in remote_targets) if remote_targets else False

                    if all_down and local_targets and remote_targets:
                        diagnosis = "TOTAL_DOWN"
                    elif remote_down and not local_down:
                        diagnosis = "WAN_DOWN"
                    elif local_down and not remote_down:
                        diagnosis = "LOCAL_DOWN"
                    elif not any_down:
                        diagnosis = "ALL_OK"
                    else:
                        diagnosis = "PARTIAL_DOWN"

                    snapshot_targets = {}
                    failed_names = []
                    csv_rows = []
                    txt_lines = []

                    for i, t in enumerate(targets):
                        status, latency = ping_results[i]
                        snapshot_targets[t['Name']] = {"status": status, "latency": latency}
                        if "FAILED" in status:
                            failed_names.append(t['Name'])

                        if is_console:
                            color = "\033[92m" if "OK" in status.upper() else "\033[91m"
                            lat_str = f"{latency}ms" if latency != "N/A" else "N/A"
                            safe_print(f"[{ts_short}] {t['Name']:<20} -> {color}{status:<17}\033[0m ({lat_str})")

                        csv_rows.append([ts_full, t['Name'], status, latency, diagnosis])
                        txt_lines.append(f"[{ts_full}] {t['Name']:<20} - {status:<20} - {latency}ms\n")

                    with state_lock:
                        last_cycle_snapshot = {
                            "timestamp": ts_full,
                            "diagnosis": diagnosis,
                            "targets": snapshot_targets
                        }

                    if not is_console:
                        _sync_tray_for_diagnosis(diagnosis, config, failed_names)

                    if config.get("enableTxtLog") and txt_lines:
                        txt_file = os.path.join(LOGS_DIR, f"Log_{today}.txt")
                        new_txt = not os.path.exists(txt_file)
                        with open(txt_file, "a", encoding='utf-8') as f_txt:
                            if new_txt:
                                f_txt.write(get_banner(with_colors=False))
                                f_txt.write("\nInizio Log Sessione\n" + "=" * 49 + "\n")
                            f_txt.writelines(txt_lines)

                    if config.get("enableCsvLog") and csv_rows:
                        csv_file = os.path.join(LOGS_DIR, f"Log_data_{today}.csv")
                        new_csv = not os.path.exists(csv_file)
                        with open(csv_file, "a", encoding='utf-8', newline='') as f_csv:
                            writer = csv.writer(f_csv)
                            if new_csv:
                                writer.writerow(["Timestamp", "Host", "Status", "LatencyMs", "Diagnosis"])
                            writer.writerows(csv_rows)

                        if config.get("enableChartHtml"):
                            now_ts = time.time()
                            if _last_chart_gen == 0.0 or (now_ts - _last_chart_gen >= CHART_GEN_INTERVAL):
                                html_report_file = os.path.join(LOGS_DIR, f"Report_{today}.html")
                                generate_static_chart(csv_file, html_report_file)
                                _last_chart_gen = now_ts
                else:
                    if is_console:
                        safe_print(f"[{ts_short}] Nessun target configurato in Config.")

                interval = max(1, int(config.get("intervalSeconds", 5)))
                if is_console:
                    deadline = time.time() + interval
                    while time.time() < deadline and monitoring_active:
                        time.sleep(min(0.5, max(0.05, deadline - time.time())))
                        cfg_check = load_config_safe()
                        if not cfg_check.get("monitoring_running", False):
                            monitoring_active = False
                            break
                else:
                    if monitoring_stop_event.wait(timeout=interval):
                        break

            except KeyboardInterrupt:
                break
            except Exception as e:
                if is_console:
                    safe_print(f"Errore nel loop: {e}")
                if is_console:
                    time.sleep(2)
                else:
                    if monitoring_stop_event.wait(timeout=2):
                        break
    finally:
        monitoring_active = False
        _last_notified_diagnosis = None
        try:
            _refresh_static_chart_for_today(last_config)
        except Exception:
            pass
        if tray_controller is not None and not is_console:
            tray_controller.update_status("standby", f"LinkSentinel Pro v{APP_VERSION} — Standby")
        if is_console:
            update_config_status(False)
            safe_print("\n[*] Monitoraggio terminato.")


def generate_static_chart(csv_path, target_html_path):
    """Genera un report HTML offline con Chart.js allineato per timestamp."""
    labels = []
    label_index = {}
    host_series = {}

    try:
        assets_dir = os.path.join(LOGS_DIR, "js_assets")
        os.makedirs(assets_dir, exist_ok=True)
        for js_file in ("chart.js", "moment.min.js", "chartjs-adapter-moment.js"):
            dest_path = os.path.join(assets_dir, js_file)
            if not os.path.exists(dest_path):
                src_path = os.path.join(JS_DIR, js_file)
                if os.path.exists(src_path):
                    shutil.copy(src_path, dest_path)

        if not os.path.exists(csv_path):
            return

        with open(csv_path, 'r', encoding='utf-8', newline='') as f:
            reader = csv.reader(f)
            next(reader, None)
            for parts in reader:
                if len(parts) < 4:
                    continue
                ts, host, _status, lat = parts[0].strip(), parts[1].strip(), parts[2].strip(), parts[3].strip()
                if not ts or not host:
                    continue
                if ts not in label_index:
                    label_index[ts] = len(labels)
                    labels.append(ts)
                if host not in host_series:
                    host_series[host] = {}
                try:
                    val = round(float(lat), 2) if lat not in ("", "N/A") else None
                except ValueError:
                    val = None
                host_series[host][ts] = val

        datasets = []
        colors = ['#5dade2', '#58d68d', '#ec7063', '#f4d03f', '#a569bd', '#48c9b0', '#f39c12']
        for i, (host, ts_map) in enumerate(sorted(host_series.items())):
            aligned_pts = [ts_map.get(ts, None) for ts in labels]
            datasets.append({
                "label": f"{host} (ms)",
                "data": aligned_pts,
                "borderColor": colors[i % len(colors)],
                "backgroundColor": colors[i % len(colors)] + "22",
                "fill": True,
                "tension": 0.3,
                "borderWidth": 2,
                "pointRadius": 0,
                "spanGaps": False
            })

        safe_csv_name = html.escape(os.path.basename(csv_path))
        html_template = f"""<!DOCTYPE html>
<html lang="it">
<head>
    <meta charset="UTF-8">
    <title>LinkSentinel Report - {safe_csv_name}</title>
    <script src="js_assets/chart.js"></script>
    <script src="js_assets/moment.min.js"></script>
    <script src="js_assets/chartjs-adapter-moment.js"></script>
    <style>
        * {{ box-sizing: border-box; }}
        html, body {{ height: 100%; margin: 0; padding: 0; overflow: hidden; }}
        body {{
            font-family: 'Segoe UI', Tahoma, sans-serif;
            background-image: linear-gradient(135deg, #1a2525 25%, transparent 25%),
                              linear-gradient(225deg, #1a2525 25%, transparent 25%),
                              linear-gradient(45deg, #1a2525 25%, transparent 25%),
                              linear-gradient(315deg, #1a2525 25%, #000000 25%);
            background-position: 4px 0, 4px 0, 0 0, 0 0;
            background-size: 4px 4px;
            background-repeat: repeat;
            color: #e1e1e1;
            display: flex;
            align-items: center;
            justify-content: center;
            padding: 15px;
        }}
        .container {{
            width: 100%; height: 100%; max-width: 1800px;
            background: rgba(30, 31, 34, 0.96);
            padding: 20px; border-radius: 12px; border: 1px solid #2e3b3b;
            box-shadow: 0 10px 30px rgba(0,0,0,0.5);
            display: flex; flex-direction: column;
        }}
        header {{ flex-shrink: 0; }}
        h2 {{ color: #74c0fc; border-bottom: 1px solid #373a40; padding-bottom: 10px; margin: 0; }}
        .info {{ color: #909296; margin: 10px 0; font-size: 0.85em; font-family: monospace; }}
        .chart-wrapper {{ flex-grow: 1; min-height: 0; width: 100%; position: relative; }}
        footer {{
            flex-shrink: 0; margin-top: 15px; padding-top: 10px;
            border-top: 1px solid #373a40; text-align: center;
            font-size: 0.75em; color: #5c5f66;
        }}
        footer a {{ color: #4682B4; text-decoration: none; }}
    </style>
</head>
<body>
    <div class="container">
        <header>
            <h2>LinkSentinel Pro - Offline Report</h2>
            <div class="info">
                DATA: {safe_csv_name} | Generato: {time.strftime("%d/%m/%Y %H:%M:%S")} | Campioni: {len(labels)}
            </div>
        </header>
        <div class="chart-wrapper">
            <canvas id="myChart"></canvas>
        </div>
        <footer>
            &copy; LinkSentinel Pro. v{APP_VERSION} - intellectual property of DraftmanCorp -
            <a href="https://github.com/DraftmanCorp/LinkSentinel-Pro./blob/main/LICENSE" target="_blank">License</a> and
            <a href="https://github.com/DraftmanCorp/LinkSentinel-Pro./releases" target="_blank">Official Repo</a> - 2026
        </footer>
    </div>
    <script>
        new Chart(document.getElementById('myChart'), {{
            type: 'line',
            data: {{
                labels: {json.dumps(labels)},
                datasets: {json.dumps(datasets)}
            }},
            options: {{
                responsive: true,
                maintainAspectRatio: false,
                interaction: {{ mode: 'index', intersect: false }},
                plugins: {{
                    legend: {{ labels: {{ color: '#e1e1e1', font: {{ size: 12 }} }} }}
                }},
                scales: {{
                    y: {{
                        beginAtZero: true,
                        title: {{ display: true, text: 'Latency (ms)', color: '#909296' }},
                        grid: {{ color: 'rgba(255, 255, 255, 0.05)' }},
                        ticks: {{ color: '#909296' }}
                    }},
                    x: {{
                        grid: {{ display: false }},
                        ticks: {{ color: '#909296', maxRotation: 0, autoSkip: true, maxTicksLimit: 12 }}
                    }}
                }}
            }}
        }});
    </script>
</body>
</html>
"""
        with open(target_html_path, "w", encoding='utf-8') as f:
            f.write(html_template)
    except Exception as e:
        safe_print(f"Errore generazione Report HTML: {e}")


def _is_monitoring_currently_running():
    """Verifica lo stato reale del monitoraggio (thread interno o processo worker esterno)."""
    global worker_process
    with state_lock:
        if worker_process is not None:
            if worker_process.poll() is None:
                return True, "console"
            worker_process = None
            update_config_status(False)
            if tray_controller is not None:
                tray_controller.update_status("standby", f"LinkSentinel Pro v{APP_VERSION} — Standby")

        if monitoring_active and monitoring_thread is not None and monitoring_thread.is_alive():
            return True, "hidden"

    return False, "standby"


def _start_hidden_monitoring():
    global monitoring_active, monitoring_thread
    is_running, mode = _is_monitoring_currently_running()
    if is_running and mode == "console":
        _stop_all_monitoring()

    update_config_status(True)
    with state_lock:
        if not (monitoring_active and monitoring_thread is not None and monitoring_thread.is_alive()):
            monitoring_stop_event.clear()
            monitoring_active = True
            monitoring_thread = threading.Thread(target=monitoring_loop, args=(False,), daemon=True)
            monitoring_thread.start()
    if tray_controller is not None:
        tray_controller.update_status("ok", f"LinkSentinel Pro v{APP_VERSION} — Running")


def _start_console_monitoring():
    global worker_process
    _stop_all_monitoring()
    update_config_status(True)

    with state_lock:
        if worker_process is not None and worker_process.poll() is None:
            return False
        if getattr(sys, 'frozen', False):
            cmd_args = [sys.executable, "--worker"]
        else:
            cmd_args = [sys.executable, os.path.abspath(__file__), "--worker"]

        popen_kwargs = {}
        if platform.system().lower() == 'windows':
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE
        worker_process = subprocess.Popen(cmd_args, **popen_kwargs)

    if tray_controller is not None:
        tray_controller.update_status("ok", f"LinkSentinel Pro v{APP_VERSION} — Running (Terminal)")
    return True


def _stop_all_monitoring():
    """Arresta in modo sicuro sia il thread hidden sia l'eventuale processo worker."""
    global monitoring_active, monitoring_thread, worker_process
    update_config_status(False)
    monitoring_active = False
    monitoring_stop_event.set()

    with state_lock:
        t = monitoring_thread
        proc = worker_process

    if t is not None and t.is_alive():
        t.join(timeout=3.0)

    if proc is not None and proc.poll() is None:
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                pass

    with state_lock:
        if monitoring_thread is not None and not monitoring_thread.is_alive():
            monitoring_thread = None
        if worker_process is not None and worker_process.poll() is not None:
            worker_process = None

    if tray_controller is not None:
        tray_controller.update_status("standby", f"LinkSentinel Pro v{APP_VERSION} — Standby")


def _shutdown_application():
    """Chiude ordinatamente monitoraggio, tray icon e processo server."""
    _stop_all_monitoring()
    if tray_controller is not None:
        tray_controller.stop()
    threading.Thread(target=lambda: (time.sleep(0.3), os._exit(0)), daemon=True).start()


def _open_logs_folder():
    try:
        os.makedirs(LOGS_DIR, exist_ok=True)
        if platform.system().lower() == "windows":
            os.startfile(LOGS_DIR)
        else:
            subprocess.Popen(["xdg-open", LOGS_DIR])
    except Exception:
        pass


@app.route('/')
def index():
    return send_from_directory(HTML_DIR, "Dashboard.html")


@app.route('/status')
def status():
    is_running, mode = _is_monitoring_currently_running()
    cfg = load_config_safe()
    with state_lock:
        snap = dict(last_cycle_snapshot)
    return jsonify({
        "version": APP_VERSION,
        "status": "running" if is_running else "standby",
        "monitoring": is_running,
        "mode": mode,
        "intervalSeconds": cfg.get("intervalSeconds", 5),
        "targetsCount": len(cfg.get("targets", [])),
        "lastCycle": snap
    })


@app.route('/config', methods=['GET', 'POST'])
def handle_config():
    if request.method == 'GET':
        return jsonify(load_config_safe())

    is_running, _ = _is_monitoring_currently_running()
    if is_running:
        return jsonify({"status": "error", "message": "Ferma il monitoraggio prima di modificare la configurazione."}), 409

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"status": "error", "message": "Payload JSON non valido."}), 400

    payload["monitoring_running"] = False
    saved = save_config_safe(payload)
    if not saved.get("targets"):
        return jsonify({"status": "error", "message": "Inserisci almeno un target valido."}), 400

    return jsonify({"status": "success", "config": saved})


@app.route('/api/test_target', methods=['POST'])
def test_single_target():
    """Esegue un test immediato (one-shot) su un target singolo dalla UI Config."""
    data = request.get_json(silent=True) or {}
    t_type = "Ping" if str(data.get("Type", "Web")).strip().lower() == "ping" else "Web"
    url = str(data.get("Url", "")).strip()
    if not url:
        return jsonify({"ok": False, "status": "INVALID", "latency": "N/A"}), 400

    st, lat = check_target({"Name": str(data.get("Name", "Test")), "Type": t_type, "Url": url})
    return jsonify({"ok": st == "UPLINK OK", "status": st, "latency": lat})


@app.route('/api/open_logs', methods=['POST'])
def api_open_logs():
    _open_logs_folder()
    return jsonify({"success": True})


@app.route('/command', methods=['POST'])
def command():
    data = request.get_json(silent=True) or {}
    cmd = data.get("command")

    if cmd == "start_console":
        started = _start_console_monitoring()
        msg = "Monitoraggio con terminale avviato." if started else "Monitoraggio con terminale già attivo."
        return jsonify({"success": True, "status": "running", "message": msg})

    elif cmd == "start_hidden":
        _start_hidden_monitoring()
        return jsonify({"success": True, "status": "running", "message": "Monitoraggio avviato."})

    elif cmd == "stop_logging":
        _stop_all_monitoring()
        return jsonify({"success": True, "status": "stopped", "message": "Monitoraggio arrestato."})

    elif cmd == "shutdown":
        _shutdown_application()
        return jsonify({"success": True, "status": "offline", "message": "Server in chiusura."})

    return jsonify({"success": False, "message": f"Comando sconosciuto: {cmd}"}), 400


@app.route('/report/summary')
def report_summary():
    """Genera un HTML summary con tutti gli eventi di down dal CSV del giorno selezionato."""
    date = request.args.get('date', time.strftime("%Y-%m-%d")).strip()
    if not DATE_RE.match(date):
        return "<h2 style='font-family:Arial;color:red'>Formato data non valido (atteso YYYY-MM-DD)</h2>", 400

    csv_file = os.path.join(LOGS_DIR, f"Log_data_{date}.csv")
    if not os.path.exists(csv_file):
        return f"<h2 style='font-family:Arial;color:orange'>Nessun CSV trovato per {html.escape(date)}</h2>", 404

    cfg = load_config_safe()
    interval_sec = max(1, int(cfg.get("intervalSeconds", 5)))
    events = []
    current_event = None

    try:
        with open(csv_file, "r", encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            header = next(reader, None)
            if not header:
                return f"<h2 style='font-family:Arial;color:orange'>CSV vuoto per {html.escape(date)}</h2>", 404
            has_diagnosis = "Diagnosis" in header

            cycles = {}
            failed_hosts_by_ts = {}
            for parts in reader:
                if len(parts) < 4:
                    continue
                ts = parts[0].strip()
                host = parts[1].strip()
                status_val = parts[2].strip()
                diagnosis = parts[4].strip() if has_diagnosis and len(parts) > 4 else (
                    "PARTIAL_DOWN" if "FAILED" in status_val else "ALL_OK"
                )
                if not ts:
                    continue
                cycles[ts] = diagnosis
                if "FAILED" in status_val and host:
                    failed_hosts_by_ts.setdefault(ts, set()).add(host)

        sorted_ts = sorted(cycles.keys())
        for ts in sorted_ts:
            diag = cycles[ts]
            if diag != "ALL_OK":
                hosts_down = failed_hosts_by_ts.get(ts, set())
                if current_event is None:
                    current_event = {
                        "start": ts, "end": ts, "type": diag,
                        "cycles": 1, "hosts": set(hosts_down)
                    }
                else:
                    current_event["end"] = ts
                    current_event["type"] = diag
                    current_event["cycles"] += 1
                    current_event["hosts"].update(hosts_down)
            else:
                if current_event is not None:
                    events.append(current_event)
                    current_event = None
        if current_event is not None:
            events.append(current_event)

    except Exception as e:
        return f"<h2 style='font-family:Arial;color:red'>Errore lettura CSV: {html.escape(str(e))}</h2>", 500

    def duration_str(start, end, cycle_count):
        try:
            fmt = "%Y-%m-%d %H:%M:%S"
            delta = int(time.mktime(time.strptime(end, fmt)) - time.mktime(time.strptime(start, fmt)))
            if delta <= 0:
                return f"~{cycle_count * interval_sec}s ({cycle_count} ciclo)"
            m, s = divmod(delta, 60)
            h, m = divmod(m, 60)
            return f"{h:02d}h {m:02d}m {s:02d}s ({cycle_count} cicli)"
        except Exception:
            return f"{cycle_count} cicli"

    diag_colors = {
        "TOTAL_DOWN": "#ff3232",
        "WAN_DOWN": "#ffa500",
        "LOCAL_DOWN": "#ffd700",
        "PARTIAL_DOWN": "#b450ff"
    }
    diag_labels = {
        "TOTAL_DOWN": "🔴 Total Down (ISP + Local)",
        "WAN_DOWN": "🟠 WAN Down (ISP)",
        "LOCAL_DOWN": "🟡 Local Down (Switch/Router)",
        "PARTIAL_DOWN": "🟣 Partial Down"
    }

    total_cycles = len(sorted_ts)
    down_cycles = sum(1 for d in cycles.values() if d != "ALL_OK")
    uptime_pct = round((1 - down_cycles / total_cycles) * 100, 2) if total_cycles else 100

    rows_html = ""
    for i, ev in enumerate(events, 1):
        color = diag_colors.get(ev["type"], "#888")
        label = diag_labels.get(ev["type"], html.escape(ev["type"]))
        dur = duration_str(ev["start"], ev["end"], ev["cycles"])
        hosts_str = html.escape(", ".join(sorted(ev["hosts"]))) if ev["hosts"] else "-"
        rows_html += f"""
        <tr>
            <td>{i}</td>
            <td>{html.escape(ev['start'])}</td>
            <td>{html.escape(ev['end'])}</td>
            <td>{html.escape(dur)}</td>
            <td><span style="color:{color};font-weight:bold">{label}</span></td>
            <td>{hosts_str}</td>
        </tr>"""

    if not rows_html:
        rows_html = "<tr><td colspan='6' style='text-align:center;color:lightgreen'>✅ Nessun evento di down registrato</td></tr>"

    safe_date = html.escape(date)
    return f"""<!DOCTYPE html>
<html lang="it">
<head>
    <meta charset="UTF-8">
    <title>LinkSentinel Pro — Report {safe_date}</title>
    <style>
        body {{ background:#0f1515; color:#e0e0e0; font-family:Arial,sans-serif; padding:30px; }}
        h1 {{ color:#74c0fc; margin-bottom:4px; }}
        h2 {{ color:#aaa; font-size:1em; font-weight:normal; margin-top:0; }}
        .actions {{ margin: 15px 0 20px; }}
        .summary-box {{ display:flex; flex-wrap:wrap; gap:30px; background:rgba(255,255,255,0.05);
            padding:20px; border-radius:10px; margin-bottom:25px; }}
        .stat {{ text-align:center; min-width:110px; }}
        .stat .val {{ font-size:2em; font-weight:bold; color:#74c0fc; }}
        .stat .lbl {{ font-size:0.8em; color:#888; }}
        table {{ width:100%; border-collapse:collapse; }}
        th {{ background:rgba(255,255,255,0.08); padding:10px; text-align:left; color:#aaa; }}
        td {{ padding:9px 10px; border-bottom:1px solid rgba(255,255,255,0.05); }}
        tr:hover td {{ background:rgba(255,255,255,0.04); }}
        .footer {{ margin-top:30px; font-size:0.75em; color:#666; text-align:center; }}
        .footer a {{ color:#74c0fc; }}
        @media print {{
            .actions {{ display:none; }}
            body {{ background:white; color:black; }}
            h1,h2 {{ color:#1971c2; }}
            .stat .val {{ color:#1971c2 !important; }}
            td,th {{ border-color:#ccc; }}
        }}
    </style>
</head>
<body>
    <h1>📊 LinkSentinel Pro — Report {safe_date}</h1>
    <h2>Generato il {time.strftime("%d/%m/%Y %H:%M:%S")}</h2>
    <div class="actions">
        <button onclick="window.print()" style="
            padding:10px 24px; background:#1971c2; color:white;
            border:none; border-radius:8px; font-size:1em; cursor:pointer;">🖨️ Salva come PDF</button>
    </div>
    <div class="summary-box">
        <div class="stat"><div class="val">{total_cycles}</div><div class="lbl">Cicli totali</div></div>
        <div class="stat"><div class="val" style="color:{'lightgreen' if uptime_pct>=95 else 'orange' if uptime_pct>=75 else '#ff4444'}">{uptime_pct}%</div><div class="lbl">Uptime</div></div>
        <div class="stat"><div class="val" style="color:#ff6b6b">{len(events)}</div><div class="lbl">Eventi down</div></div>
        <div class="stat"><div class="val">{down_cycles}</div><div class="lbl">Cicli in down</div></div>
    </div>
    <table>
        <thead><tr><th>#</th><th>Inizio</th><th>Fine</th><th>Durata</th><th>Tipo</th><th>Target coinvolti</th></tr></thead>
        <tbody>{rows_html}</tbody>
    </table>
    <div class="footer">&copy; LinkSentinel Pro. {APP_VERSION} — <a href="https://www.draftmancorp.com" target="_blank">DraftmanCorp.</a> 2026</div>
</body>
</html>"""


@app.route('/logs/list')
def list_logs():
    """Restituisce la lista dei CSV e TXT disponibili nella cartella logs, dal più recente."""
    try:
        files = sorted(
            [f for f in os.listdir(LOGS_DIR) if f.startswith("Log_data_") and f.endswith(".csv")],
            reverse=True
        )
        txt_files = sorted(
            [f for f in os.listdir(LOGS_DIR) if f.startswith("Log_") and f.endswith(".txt")],
            reverse=True
        )
        return jsonify({"files": files, "txtFiles": txt_files})
    except Exception as e:
        return jsonify({"files": [], "txtFiles": [], "error": str(e)})


@app.route('/logs/<path:filename>')
def serve_log(filename):
    if '..' in filename or filename.startswith('/'):
        abort(403)
    return send_from_directory(LOGS_DIR, filename)


@app.route('/css/<path:filename>')
def serve_css(filename):
    candidate = os.path.join(CSS_DIR, filename)
    if os.path.isfile(candidate):
        return send_from_directory(CSS_DIR, filename)
    for f in os.listdir(CSS_DIR):
        if f.lower() == filename.lower():
            return send_from_directory(CSS_DIR, f)
    abort(404)


@app.route('/js/<path:filename>')
def serve_js(filename):
    return send_from_directory(JS_DIR, filename)


@app.route('/icon.svg')
def serve_icon():
    return send_from_directory(HTML_DIR, "icon.svg")


@app.route('/<path:path>')
def static_proxy(path):
    filename = path.split('/')[-1]
    for folder in (HTML_DIR, JS_DIR, CSS_DIR):
        p = os.path.join(folder, path)
        if os.path.isfile(p):
            return send_from_directory(os.path.dirname(p), os.path.basename(p))
        p_file = os.path.join(folder, filename)
        if os.path.isfile(p_file):
            return send_from_directory(folder, filename)
    return abort(404)


def _is_already_running(host, port):
    try:
        r = req_lib.get(f"http://{host}:{port}/status", timeout=1.0)
        return r.status_code == 200 and "monitoring" in r.json()
    except Exception:
        return False


def _is_port_occupied(host, port):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            return s.connect_ex((host, port)) == 0
    except OSError:
        return False


def _init_tray(dash_url):
    global tray_controller
    tray_controller = TrayController(
        ico_path=ICO_PATH,
        version=APP_VERSION,
        on_open_dashboard=lambda: webbrowser.open(dash_url),
        on_toggle_monitoring=lambda: (
            _stop_all_monitoring() if _is_monitoring_currently_running()[0] else _start_hidden_monitoring()
        ),
        on_start_console=_start_console_monitoring,
        on_open_logs=_open_logs_folder,
        on_exit=_shutdown_application,
        is_running_cb=lambda: _is_monitoring_currently_running()[0],
    )
    tray_controller.start()


if __name__ == "__main__":
    if "--worker" in sys.argv:
        time.sleep(0.3)
        monitoring_loop(is_console=True)
    else:
        hide_console()

        url = f"http://{APP_HOST}:{APP_PORT}"
        if _is_already_running(APP_HOST, APP_PORT):
            webbrowser.open(url)
            sys.exit(0)

        if _is_port_occupied(APP_HOST, APP_PORT):
            msg = f"La porta {APP_PORT} è già occupata da un'altra applicazione."
            safe_print(f"[!] {msg}")
            if platform.system().lower() == 'windows' and getattr(sys, 'frozen', False):
                ctypes.windll.user32.MessageBoxW(0, msg, f"LinkSentinel Pro v{APP_VERSION}", 0x10)
            sys.exit(1)

        _init_tray(url)

        config = load_config_safe()
        if config.get("autoStart", False):
            _start_hidden_monitoring()
            safe_print("[*] Autostart: monitoraggio avviato automaticamente.")
        else:
            update_config_status(False)

        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
        if _HAS_WAITRESS:
            waitress_serve(app, host=APP_HOST, port=APP_PORT, threads=8)
        else:
            app.run(host=APP_HOST, port=APP_PORT, debug=False, use_reloader=False)
