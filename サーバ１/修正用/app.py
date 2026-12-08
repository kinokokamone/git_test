import json
import os
import time
from pathlib import Path
from urllib import error, parse, request

from flask import Flask, jsonify, request as flask_request

PROMETHEUS_URL = os.environ.get("PROMETHEUS_URL", "http://prometheus:9090")
PORT = int(os.environ.get("PORT", "8000"))
HTML_DIR = Path(__file__).parent / "html"

# キャラクターの種類。負荷ツールの画面のボタンで切り替え、表示サイトは /api/metrics の "skin" で受け取る。
# サーバーAを再起動するとスライム（最初の種類）に戻る
SKINS = {"robot": "ロボット", "slime": "スライム"}
current_skin = "slime"

SERVERS = ["web1", "web2"]

DISK_DEV = 'device=~"sd[a-z]+|vd[a-z]+|nvme[0-9]+n[0-9]+"'
DISK_READ = 'sum by (server) (irate(node_disk_read_bytes_total{job="web_servers",' + DISK_DEV + '}[5s])) / 1024'
DISK_WRITE = 'sum by (server) (irate(node_disk_written_bytes_total{job="web_servers",' + DISK_DEV + '}[5s])) / 1024'

SERVER_QUERIES = [
    ("up", 'nginx_up{job="nginx"}', "server"),
    ("rps", 'sum by (server) (rate(nginx_http_requests_total{job="nginx"}[1500ms]))', "server"),   # 集める間隔（0.5秒）の3倍
    ("cpu", '100 - avg by (server) (irate(node_cpu_seconds_total{job="web_servers",mode="idle"}[5s])) * 100', "server"),
    ("response_ms", 'probe_duration_seconds{job="blackbox"} * 1000', "server"),
    # ここから追加したメトリクス（サーバーごと）
    ("availability", 'avg_over_time(probe_success{job="blackbox"}[5m]) * 100', "server"),
    ("p95_ms", 'quantile_over_time(0.95, probe_duration_seconds{job="blackbox"}[1m]) * 1000', "server"),
    ("p99_ms", 'quantile_over_time(0.99, probe_duration_seconds{job="blackbox"}[1m]) * 1000', "server"),
    ("error_rate", 'avg_over_time((probe_http_status_code{job="blackbox"} >= bool 500)[1m:1s]) * 100', "server"),
    ("connections", 'nginx_connections_active{job="nginx"}', "server"),
    ("memory_mb", 'sum by (server) (node_memory_MemTotal_bytes{job="web_servers"} - node_memory_MemAvailable_bytes{job="web_servers"}) / 1024 / 1024', "server"),
    # 読み込みと書き込みは別々に合計してから足す（1つの rate() にまとめると、同じラベルの値が2つでき、Prometheus が 422 を返す）
    # 片方しか出ない環境でも値が出るよう、or でつなぐ
    ("disk_kbps", '(' + DISK_READ + ' + ' + DISK_WRITE + ') or ' + DISK_READ + ' or ' + DISK_WRITE, "server"),
    ("net_rx_kbps", 'sum by (server) (irate(node_network_receive_bytes_total{job="web_servers",device!~"lo|docker.*|veth.*"}[5s])) / 1024', "server"),
    ("net_tx_kbps", 'sum by (server) (irate(node_network_transmit_bytes_total{job="web_servers",device!~"lo|docker.*|veth.*"}[5s])) / 1024', "server"),
]

TOTAL_QUERIES = [
    # LB の ON/OFF：VM2(LB)にブラックボックスで届けば 1、届かなければ 0
    ("lb_up", 'probe_success{job="blackbox",server="lb"}'),
    ("response_ms", 'probe_duration_seconds{job="blackbox",server="lb"} * 1000'),
    # ここから追加したメトリクス（LB を通したとき）
    ("availability", 'avg_over_time(probe_success{job="blackbox",server="lb"}[5m]) * 100'),
    ("p95_ms", 'quantile_over_time(0.95, probe_duration_seconds{job="blackbox",server="lb"}[1m]) * 1000'),
    ("p99_ms", 'quantile_over_time(0.99, probe_duration_seconds{job="blackbox",server="lb"}[1m]) * 1000'),
    ("error_rate", 'avg_over_time((probe_http_status_code{job="blackbox",server="lb"} >= bool 500)[1m:1s]) * 100'),
    ("connections", 'nginx_connections_active{job="nginx",server="lb"}'),
]

_opener = request.build_opener(request.ProxyHandler({}))


def query_prometheus(promql):
    url = f"{PROMETHEUS_URL}/api/v1/query?" + parse.urlencode({"query": promql})
    try:
        with _opener.open(url, timeout=3) as res:
            return json.load(res)["data"]["result"]
    except error.HTTPError as e:
        # Prometheus には届いたが、その問い合わせだけ失敗した（400・422 など）。
        # その項目だけ「データなし」にして、ほかの項目は出す。届かないとき（URLError）は今までどおり 502 にする
        print(f"問い合わせに失敗（{e.code}）: {promql}", flush=True)
        return []


def to_number(r):
    return round(float(r["value"][1]), 2)


def collect():
    data = {"time": time.time(), "servers": {name: {} for name in SERVERS}}

    for key, promql, label in SERVER_QUERIES:
        for name in SERVERS:
            data["servers"][name][key] = None
        for r in query_prometheus(promql):
            name = r["metric"].get(label)
            if name in SERVERS:
                data["servers"][name][key] = to_number(r)

    for key, promql in TOTAL_QUERIES:
        result = query_prometheus(promql)
        data[key] = to_number(result[0]) if result else None

    data["skin"] = current_skin
    return data


app = Flask(__name__, static_folder=str(HTML_DIR), static_url_path="")


@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.get("/api/metrics")
def metrics():
    try:
        return jsonify(collect())
    except Exception as e:
        return jsonify({"error": str(e)}), 502


@app.route("/api/skin", methods=["GET", "POST"])
def skin():
    global current_skin
    if flask_request.method == "POST":
        value = (flask_request.get_json(silent=True) or {}).get("skin")
        if value not in SKINS:
            return jsonify(message="キャラクターの種類が正しくありません。"), 400
        current_skin = value
        return jsonify(skin=current_skin, message=f"キャラクターを{SKINS[current_skin]}にしました。")
    return jsonify(skin=current_skin)


@app.get("/api/raw")
def raw():
    try:
        queries = [q[:2] for q in SERVER_QUERIES] + TOTAL_QUERIES
        return jsonify({key: query_prometheus(promql) for key, promql in queries})
    except Exception as e:
        return jsonify({"error": str(e)}), 502


if __name__ == "__main__":
    print(f"Prometheus: {PROMETHEUS_URL}")
    print(f"http://localhost:{PORT} を開いてください")
    app.run(host="0.0.0.0", port=PORT)
