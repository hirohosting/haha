#!/usr/bin/env python3
"""
Pyrunner Hiro Hosting
Panel deploy, monitor, file manager, dan log untuk bot Python.

Login default : admin / admin123  (override: HIRO_USER, HIRO_PASS)
Jalankan      : python3 app.py  ->  http://0.0.0.0:2121
"""
from __future__ import annotations

import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import zipfile
from datetime import timedelta
from functools import wraps

import psutil
from flask import (
    Flask,
    jsonify,
    redirect,
    render_template_string,
    request,
    session,
    url_for,
)
from werkzeug.utils import secure_filename

# --------------------------------------------------------------------------
# Konfigurasi
# --------------------------------------------------------------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BOTS_DIR = os.path.join(BASE_DIR, "bots")
os.makedirs(BOTS_DIR, exist_ok=True)

APP_USER = os.environ.get("HIRO_USER", "admin")
APP_PASS = os.environ.get("HIRO_PASS", "admin123")

MAX_UPLOAD = 128 * 1024 * 1024          # 128 MB
MAX_UNZIP = 512 * 1024 * 1024           # 512 MB setelah ekstrak
LOG_TAIL = 20000                        # karakter log yang dikirim
TERM_TIMEOUT = 5.0                      # detik sebelum SIGKILL
LOGIN_WINDOW = 300                      # detik
LOGIN_MAX_TRIES = 8
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")

app = Flask(__name__)
app.secret_key = os.environ.get("HIRO_SECRET") or secrets.token_hex(32)
app.config.update(
    MAX_CONTENT_LENGTH=MAX_UPLOAD,
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    JSON_SORT_KEYS=False,
)

BOT_LOCK = threading.RLock()
LOGIN_LOCK = threading.Lock()
_LOGIN_FAILS: dict[str, list[float]] = {}
_net_prev: tuple[psutil._common.snetio, float] | None = None
_net_lock = threading.Lock()

psutil.cpu_percent(interval=None)  # pemanasan agar nilai pertama tidak 0

HTML = r"""
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta name="csrf-token" content="{{ csrf }}">
    <title>Pyrunner Hiro Hosting</title>
    <style>
        @import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;700&family=Inter:wght@400;500;600;700;800&display=swap');
        :root {
            --bg: #050505;
            --panel: rgba(20, 20, 25, 0.6);
            --panel-solid: #121217;
            --border: rgba(255, 255, 255, 0.08);
            --text: #f8fafc;
            --text2: #94a3b8;
            --primary: #3b82f6;
            --primary-hover: #2563eb;
            --green: #10b981;
            --red: #ef4444;
            --purple: #8b5cf6;
            --warning: #eab308;
            --glass-blur: blur(16px);
        }
        * { box-sizing: border-box; margin: 0; padding: 0; font-family: 'Inter', sans-serif; }

        body {
            background-color: var(--bg);
            background-image:
                radial-gradient(circle at 15% 50%, rgba(59, 130, 246, 0.15), transparent 25%),
                radial-gradient(circle at 85% 30%, rgba(139, 92, 246, 0.15), transparent 25%);
            background-attachment: fixed;
            color: var(--text);
            display: flex;
            height: 100vh;
            overflow: hidden;
        }

        .sidebar { width: 260px; background: var(--panel); backdrop-filter: var(--glass-blur); border-right: 1px solid var(--border); display: flex; flex-direction: column; padding: 24px 0; z-index: 10; }
        .logo { font-size: 22px; font-weight: 800; color: var(--text); padding: 0 24px 30px; display: flex; align-items: center; gap: 10px; letter-spacing: -0.5px; }
        .logo span { color: var(--primary); }
        .menu { list-style: none; padding: 0 12px; }
        .menu li { padding: 14px 16px; color: var(--text2); cursor: pointer; display: flex; align-items: center; gap: 12px; font-weight: 600; font-size: 14px; transition: 0.2s; position: relative; border-radius: 10px; margin-bottom: 4px; }
        .menu li:hover { background: rgba(255, 255, 255, 0.05); color: var(--text); }
        .menu li.active { background: rgba(59, 130, 246, 0.15); color: #93c5fd; border-left: 3px solid var(--primary); border-radius: 4px 10px 10px 4px; }

        .main { flex: 1; padding: 30px 40px; overflow-y: auto; width: 100%; position: relative; z-index: 1; }
        .header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 30px; }
        .header h1 { font-size: 26px; font-weight: 800; letter-spacing: -0.5px; }
        .os-info { font-family: 'JetBrains Mono', monospace; font-size: 11px; color: var(--text2); background: var(--panel); backdrop-filter: var(--glass-blur); padding: 10px 18px; border-radius: 12px; border: 1px solid var(--border); display: flex; gap: 15px; flex-wrap: wrap; }

        .stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 20px; margin-bottom: 40px; }
        .card { background: var(--panel); backdrop-filter: var(--glass-blur); padding: 24px; border-radius: 16px; border: 1px solid var(--border); transition: transform 0.2s; }
        .card:hover { transform: translateY(-2px); box-shadow: 0 10px 25px -5px rgba(0,0,0,0.5); }
        .card-title { font-size: 11px; color: var(--text2); text-transform: uppercase; letter-spacing: 1px; margin-bottom: 12px; font-weight: 700; }
        .card-val { font-size: 32px; font-weight: 800; font-family: 'JetBrains Mono', monospace; }
        .bar-bg { width: 100%; height: 6px; background: rgba(255,255,255,0.1); border-radius: 4px; margin-top: 16px; overflow: hidden; }
        .bar-fill { height: 100%; background: linear-gradient(90deg, var(--primary), var(--purple)); border-radius: 4px; transition: width 0.5s; }

        .section-title { font-size: 18px; font-weight: 800; margin-bottom: 20px; display: flex; justify-content: space-between; align-items: center; }
        .btn { padding: 10px 18px; border-radius: 10px; border: none; font-weight: 700; cursor: pointer; transition: 0.2s; font-size: 13px; text-decoration: none; display: inline-flex; align-items: center; justify-content: center; gap: 8px; z-index: 5; position: relative; }
        .btn-green { background: linear-gradient(135deg, #10b981, #059669); color: #fff; box-shadow: 0 4px 12px rgba(16, 185, 129, 0.2); }
        .btn-green:hover { filter: brightness(1.1); transform: translateY(-1px); }
        .btn-green:disabled { opacity: 0.6; cursor: not-allowed; transform: none; }
        .btn-primary { background: linear-gradient(135deg, #3b82f6, #2563eb); color: #fff; box-shadow: 0 4px 12px rgba(59, 130, 246, 0.2); }
        .btn-primary:hover { filter: brightness(1.1); transform: translateY(-1px); }

        .btn-toggle { padding: 8px 14px; border-radius: 8px; font-weight: 700; font-size: 13px; cursor: pointer; display: inline-flex; align-items: center; justify-content: center; gap: 6px; border: 1px solid transparent; transition: 0.2s; background: transparent; }
        .btn-toggle.start { color: #fff; background: rgba(16, 185, 129, 0.15); border-color: rgba(16, 185, 129, 0.3); }
        .btn-toggle.start:hover { background: rgba(16, 185, 129, 0.3); }
        .btn-toggle.stop { color: #f43f5e; background: rgba(244, 63, 94, 0.15); border-color: rgba(244, 63, 94, 0.3); }
        .btn-toggle.stop:hover { background: rgba(244, 63, 94, 0.3); }

        .btn-restart { color: #eab308; border: 1px solid rgba(234, 179, 8, 0.3); background: rgba(234, 179, 8, 0.1); padding: 8px 12px; border-radius: 8px; font-weight: 600; font-size: 13px; cursor: pointer; display: inline-flex; align-items: center; gap: 6px; transition: 0.2s; }
        .btn-restart:hover { background: rgba(234, 179, 8, 0.2); }
        .btn-log { color: #38bdf8; border: 1px solid rgba(56, 189, 248, 0.3); background: rgba(56, 189, 248, 0.1); padding: 8px 12px; border-radius: 8px; font-weight: 600; font-size: 13px; cursor: pointer; display: inline-flex; align-items: center; gap: 6px; transition: 0.2s; }
        .btn-log:hover { background: rgba(56, 189, 248, 0.2); }
        .btn-files { color: var(--text); border: 1px solid var(--border); background: rgba(255, 255, 255, 0.05); padding: 8px 12px; border-radius: 8px; font-weight: 600; font-size: 13px; cursor: pointer; display: inline-flex; align-items: center; gap: 6px; transition: 0.2s; }
        .btn-files:hover { background: rgba(255, 255, 255, 0.1); }
        .btn-delete { color: #f43f5e; border: 1px solid rgba(244, 63, 94, 0.3); background: transparent; padding: 8px 10px; border-radius: 8px; font-weight: 600; font-size: 13px; cursor: pointer; display: inline-flex; align-items: center; gap: 6px; transition: 0.2s; }
        .btn-delete:hover { background: rgba(244, 63, 94, 0.15); }
        .btn-stop { color: #f43f5e; border: 1px solid rgba(244, 63, 94, 0.3); background: rgba(244, 63, 94, 0.1); padding: 8px 14px; border-radius: 8px; font-weight: 700; font-size: 13px; cursor: pointer; transition: 0.2s; }
        .btn-stop:hover { background: rgba(244, 63, 94, 0.25); }

        .table-wrap { width: 100%; overflow-x: auto; -webkit-overflow-scrolling: touch; background: var(--panel); backdrop-filter: var(--glass-blur); border-radius: 16px; border: 1px solid var(--border); }
        table { width: 100%; border-collapse: collapse; min-width: 700px; }
        th, td { padding: 18px 20px; text-align: left; border-bottom: 1px solid var(--border); font-size: 14px; vertical-align: middle; }
        th { background: rgba(255,255,255,0.02); color: var(--text2); font-weight: 600; font-size: 12px; text-transform: uppercase; letter-spacing: 0.5px; }
        tr:last-child td { border-bottom: none; }
        tr:hover td { background: rgba(255,255,255,0.01); }
        .badge { padding: 6px 12px; border-radius: 20px; font-size: 11px; font-weight: 700; font-family: 'JetBrains Mono', monospace; text-transform: uppercase; letter-spacing: 0.5px; white-space: nowrap; }
        .badge-run { background: rgba(16, 185, 129, 0.15); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.3); }
        .badge-stop { background: rgba(239, 68, 68, 0.15); color: #f87171; border: 1px solid rgba(239, 68, 68, 0.3); }
        .mono { font-family: 'JetBrains Mono', monospace; color: var(--text2); word-break: break-all; }
        .actions { display: flex; gap: 8px; flex-wrap: wrap; }
        .empty { text-align: center; color: var(--text2); padding: 40px; }

        .deploy-box { background: var(--panel); backdrop-filter: var(--glass-blur); padding: 30px; border-radius: 16px; border: 1px solid var(--border); margin-bottom: 30px; max-width: 700px; }
        .form-group { margin-bottom: 25px; }
        .form-group label { display: block; margin-bottom: 8px; font-size: 12px; color: var(--text2); font-weight: 700; letter-spacing: 0.5px; text-transform: uppercase; }
        .form-group label span { color: var(--red); }
        .form-group input[type="text"], .form-group input[type="password"] { width: 100%; padding: 14px; background: rgba(0,0,0,0.3); border: 1px solid var(--border); color: var(--text); border-radius: 10px; font-family: 'JetBrains Mono', monospace; font-size: 14px; transition: 0.2s; }
        .form-group input[type="text"]:focus, .form-group input[type="password"]:focus { outline: none; border-color: var(--primary); box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.2); }
        .form-group small { display: block; margin-top: 6px; font-size: 12px; color: var(--text2); }

        .drop-zone { border: 2px dashed var(--border); border-radius: 12px; padding: 40px 20px; text-align: center; cursor: pointer; transition: 0.2s; background: rgba(255,255,255,0.01); position: relative; }
        .drop-zone:hover, .drop-zone.dragover { border-color: var(--primary); background: rgba(59, 130, 246, 0.05); }
        .drop-zone svg { width: 48px; height: 48px; fill: var(--text2); margin-bottom: 15px; }
        .drop-zone h3 { font-size: 16px; margin-bottom: 5px; color: var(--text); }
        .drop-zone p { font-size: 13px; color: var(--text2); }
        .drop-zone input[type="file"] { position: absolute; top: 0; left: 0; width: 100%; height: 100%; opacity: 0; cursor: pointer; }
        .file-name-display { margin-top: 10px; font-size: 13px; color: var(--primary); font-weight: bold; font-family: 'JetBrains Mono', monospace; word-break: break-all; }

        .page { display: none; animation: fadeIn 0.3s ease; }
        .page.active { display: block; }
        @keyframes fadeIn { from { opacity: 0; transform: translateY(5px); } to { opacity: 1; transform: translateY(0); } }

        .fm-layout { display: flex; gap: 20px; min-height: 420px; height: calc(100vh - 150px); flex-direction: row; }
        .fm-sidebar { width: 260px; background: var(--panel); backdrop-filter: var(--glass-blur); border: 1px solid var(--border); border-radius: 16px; padding: 20px; overflow-y: auto; }
        .fm-bot-item { padding: 14px; border-radius: 10px; cursor: pointer; font-weight: 600; margin-bottom: 5px; transition: 0.2s; color: var(--text2); word-break: break-all; }
        .fm-bot-item:hover { background: rgba(255,255,255,0.05); color: var(--text); }
        .fm-bot-item.active { background: rgba(59, 130, 246, 0.15); color: #93c5fd; border: 1px solid rgba(59, 130, 246, 0.3); }
        .fm-main { flex: 1; background: var(--panel); backdrop-filter: var(--glass-blur); border: 1px solid var(--border); border-radius: 16px; display: flex; flex-direction: column; overflow: hidden; min-width: 0; }
        .fm-toolbar { padding: 20px; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px; }
        .fm-path { font-family: 'JetBrains Mono', monospace; color: var(--text2); font-size: 13px; background: rgba(0,0,0,0.2); padding: 8px 12px; border-radius: 8px; word-break: break-all; }
        .fm-files { flex: 1; padding: 20px; overflow-y: auto; }
        .fm-item { padding: 14px 18px; border-radius: 10px; display: flex; justify-content: space-between; align-items: center; gap: 10px; transition: 0.2s; border: 1px solid transparent; }
        .fm-item:hover { background: rgba(255,255,255,0.03); border-color: var(--border); }
        .fm-item-name { display: flex; align-items: center; gap: 12px; font-weight: 600; word-break: break-all; min-width: 0; }
        .fm-item-act { display: flex; gap: 5px; flex-shrink: 0; }
        .fm-item-act button { padding: 6px 10px; font-size: 11px; }

        .editor-modal, .log-modal { display: none; position: fixed; top: 0; left: 0; width: 100%; height: 100%; background: rgba(0,0,0,0.7); backdrop-filter: blur(4px); z-index: 10000; justify-content: center; align-items: center; animation: fadeIn 0.2s ease; }
        .editor-box, .log-box { background: var(--panel-solid); width: 90%; height: 90%; border-radius: 16px; border: 1px solid var(--border); display: flex; flex-direction: column; box-shadow: 0 25px 50px -12px rgba(0, 0, 0, 0.5); overflow: hidden; }
        .editor-header { padding: 20px 24px; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; gap: 12px; background: rgba(255,255,255,0.02); }
        .editor-header h3 { color: var(--text); word-break: break-all; }
        .editor-textarea { flex: 1; width: 100%; background: #0d0d14; color: #e2e8f0; border: none; padding: 24px; font-family: 'JetBrains Mono', monospace; font-size: 14px; resize: none; outline: none; line-height: 1.6; min-height: 200px; tab-size: 4; }
        .editor-footer { padding: 20px 24px; border-top: 1px solid var(--border); display: flex; justify-content: flex-end; gap: 12px; background: rgba(255,255,255,0.02); }
        .log-content { flex: 1; color: #34d399; padding: 24px; font-family: 'JetBrains Mono', monospace; font-size: 13px; overflow-y: auto; white-space: pre-wrap; background: #000; word-break: break-all; }

        .login-wrapper { display: flex; justify-content: center; align-items: center; width: 100vw; height: 100vh; background-color: var(--bg); background-image: radial-gradient(circle at 50% 50%, rgba(59, 130, 246, 0.15), transparent 40%), radial-gradient(circle at 80% 20%, rgba(139, 92, 246, 0.15), transparent 30%); }
        .login-box { background: rgba(20, 20, 25, 0.65); backdrop-filter: blur(20px); -webkit-backdrop-filter: blur(20px); padding: 50px 40px; border-radius: 24px; border: 1px solid rgba(255,255,255,0.1); width: 100%; max-width: 400px; text-align: center; box-shadow: 0 30px 60px -15px rgba(0, 0, 0, 0.7), inset 0 1px 0 rgba(255,255,255,0.1); position: relative; overflow: hidden; }
        .login-box::before { content: ''; position: absolute; top: 0; left: 0; right: 0; height: 2px; background: linear-gradient(90deg, transparent, var(--primary), transparent); }
        .login-box h2 { font-size: 26px; font-weight: 800; margin-bottom: 35px; letter-spacing: -0.5px; background: linear-gradient(135deg, #fff, #94a3b8); -webkit-background-clip: text; -webkit-text-fill-color: transparent; display: flex; justify-content: center; align-items: center; gap: 10px; }
        .login-box h2 svg { width: 28px; height: 28px; fill: var(--primary); filter: drop-shadow(0 0 10px rgba(59, 130, 246, 0.5)); }
        .login-box .form-group input { background: rgba(0,0,0,0.4); border: 1px solid rgba(255,255,255,0.1); padding: 16px; font-family: 'Inter', sans-serif; font-size: 14px; text-align: center; color: #fff; }
        .login-box .form-group input::placeholder { color: rgba(255,255,255,0.3); }
        .login-box .form-group input:focus { border-color: var(--primary); box-shadow: 0 0 0 4px rgba(59, 130, 246, 0.15); }
        .btn-login { width: 100%; padding: 16px; background: linear-gradient(135deg, #3b82f6, #2563eb); color: #fff; border: none; border-radius: 12px; font-weight: 700; font-size: 15px; cursor: pointer; transition: 0.3s; margin-top: 10px; box-shadow: 0 8px 20px -6px rgba(59, 130, 246, 0.6); }
        .btn-login:hover { transform: translateY(-2px); box-shadow: 0 12px 25px -6px rgba(59, 130, 246, 0.8); filter: brightness(1.1); }

        .bottom-nav { display: none; position: fixed; bottom: 0; left: 0; width: 100%; background: rgba(15, 15, 20, 0.9); backdrop-filter: blur(10px); border-top: 1px solid var(--border); justify-content: space-around; align-items: center; padding: 12px 0 20px 0; z-index: 99999; }
        .bottom-nav-item { display: flex; flex-direction: column; align-items: center; color: var(--text2); font-size: 11px; font-weight: 600; cursor: pointer; text-decoration: none; gap: 6px; padding: 8px 16px; border-radius: 12px; transition: 0.2s; position: relative; }
        .bottom-nav-item.active { color: #93c5fd; background-color: rgba(59, 130, 246, 0.15); }
        .bottom-nav-item svg { width: 24px; height: 24px; fill: currentColor; transition: 0.2s; }
        .bottom-nav-item.active svg { fill: var(--primary); }

        .alert-error { background-color: rgba(239, 68, 68, 0.1); color: #f87171; border: 1px solid rgba(239, 68, 68, 0.3); padding: 16px; border-radius: 12px; margin-bottom: 24px; font-weight: 600; font-family: 'JetBrains Mono', monospace; font-size: 13px; display: none; white-space: pre-wrap; }
        .alert-ok { background-color: rgba(16, 185, 129, 0.1); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.3); padding: 16px; border-radius: 12px; margin-bottom: 24px; font-weight: 600; font-family: 'JetBrains Mono', monospace; font-size: 13px; display: none; white-space: pre-wrap; }

        .log-analysis { background: rgba(255, 255, 255, 0.05); border-left: 4px solid var(--primary); padding: 12px 15px; margin-bottom: 15px; border-radius: 4px; font-family: 'Inter', sans-serif; font-size: 14px; font-weight: 600; color: var(--text); display: none; }
        .log-analysis.error { border-left-color: var(--red); background: rgba(239, 68, 68, 0.1); color: #fca5a5; }
        .log-analysis.warning { border-left-color: var(--warning); background: rgba(234, 179, 8, 0.1); color: #fde047; }
        .log-analysis.success { border-left-color: var(--green); background: rgba(16, 185, 129, 0.1); color: #6ee7b7; }
        .log-analysis.info { border-left-color: var(--primary); background: rgba(56, 189, 248, 0.1); color: #bae6fd; }

        .toast-wrap { position: fixed; right: 24px; bottom: 24px; display: flex; flex-direction: column; gap: 10px; z-index: 20000; pointer-events: none; }
        .toast { padding: 14px 18px; border-radius: 12px; font-size: 13px; font-weight: 700; border: 1px solid var(--border); background: var(--panel-solid); color: var(--text); box-shadow: 0 12px 30px -10px rgba(0,0,0,0.7); animation: fadeIn 0.2s ease; max-width: 340px; }
        .toast.ok { border-color: rgba(16, 185, 129, 0.4); color: #6ee7b7; }
        .toast.err { border-color: rgba(239, 68, 68, 0.4); color: #fca5a5; }

        @media (max-width: 768px) {
            body { flex-direction: column; }
            .sidebar { display: none; }
            .main { padding: 20px; padding-bottom: 100px; }
            .fm-layout { flex-direction: column; height: auto; }
            .fm-sidebar { width: 100%; max-height: 200px; }
            .bottom-nav { display: flex; }
            th:nth-child(3), td:nth-child(3),
            th:nth-child(4), td:nth-child(4) { display: none; }
            table { min-width: 100%; }
            th, td { padding: 14px 10px; font-size: 13px; }
            .toast-wrap { right: 12px; left: 12px; bottom: 96px; }
            .toast { max-width: none; }
        }
    </style>
</head>
<body>
    <div class="toast-wrap" id="toasts"></div>

    {% if not session.get('logged_in') %}
    <div class="login-wrapper">
        <div class="login-box">
            <h2>
                <svg viewBox="0 0 24 24"><path d="M19,9H15V3H9V9H5L12,16L19,9M5,18V20H19V18H5Z"/></svg>
                PYRUNNER HIRO HOSTING
            </h2>
            <form method="POST" action="/login" autocomplete="off">
                <input type="hidden" name="_csrf" value="{{ csrf }}">
                <div class="form-group"><input type="text" name="username" placeholder="Username" required autocomplete="username"></div>
                <div class="form-group"><input type="password" name="password" placeholder="Password" required autocomplete="current-password"></div>
                <button type="submit" class="btn-login">Sign In</button>
            </form>
            {% if error %}<p style="color:var(--red); margin-top:15px; font-size:14px;">{{ error }}</p>{% endif %}
        </div>
    </div>
    {% else %}

    <div class="sidebar">
        <div class="logo">⚡ <span>PYRUNNER</span> HIRO</div>
        <ul class="menu">
            <li id="nav-monitor-desktop" class="active" onclick="showPage('monitor', this, 'nav-monitor-mobile')">📊 Monitor</li>
            <li id="nav-bots-desktop" onclick="showPage('bots', this, 'nav-bots-mobile')">🤖 Bots</li>
            <li id="nav-deploy-desktop" onclick="showPage('deploy', this, 'nav-deploy-mobile')">📦 Deploy</li>
            <li id="nav-files-desktop" onclick="showPage('files', this, 'nav-files-mobile'); FM.open();">📁 Files</li>
            <li onclick="location.href='/logout'" style="color:var(--red); margin-top:auto; border-top: 1px solid var(--border); border-radius: 0;">🚪 Logout</li>
        </ul>
    </div>

    <div class="main">
        <div id="page-monitor" class="page active">
            <div class="header">
                <h1>Monitor</h1>
                <div class="os-info">Hostname: <span id="hostname">vps-cloud</span> <span id="os-name">OS: {{ os_name }}</span></div>
            </div>
            <div class="stats">
                <div class="card"><div class="card-title">CPU Usage</div><div class="card-val" id="stat-cpu">0%</div><div class="bar-bg"><div class="bar-fill" id="bar-cpu" style="width:0%"></div></div></div>
                <div class="card"><div class="card-title">Memory</div><div class="card-val" id="stat-ram">0%</div><div class="bar-bg"><div class="bar-fill" id="bar-ram" style="width:0%"></div></div></div>
                <div class="card"><div class="card-title">Disk</div><div class="card-val" id="stat-disk">0%</div><div class="bar-bg"><div class="bar-fill" id="bar-disk" style="width:0%"></div></div></div>
                <div class="card"><div class="card-title">Network</div><div class="card-val" id="stat-net" style="font-size:24px;">↓0 ↑0 KB/s</div></div>
            </div>
            <div class="section-title">BOTS <button onclick="showPage('deploy', document.getElementById('nav-deploy-desktop'), 'nav-deploy-mobile')" class="btn btn-green">+ Deploy</button></div>
            <div class="table-wrap">
                <table>
                    <thead><tr><th>Status</th><th>Nama</th><th>Command</th><th>PID</th><th>Aksi</th></tr></thead>
                    <tbody id="tbody-monitor"><tr><td colspan="5" class="empty">Memuat...</td></tr></tbody>
                </table>
            </div>
        </div>

        <div id="page-bots" class="page">
            <div class="header"><h1>Bots Manager</h1></div>
            <div style="margin-bottom: 24px; display:flex; gap:10px; flex-wrap:wrap;">
                <button class="btn btn-primary" onclick="BOTS.refresh(true)">↻ Refresh</button>
                <button onclick="showPage('deploy', document.getElementById('nav-deploy-desktop'), 'nav-deploy-mobile')" class="btn btn-green">+ Deploy Bot</button>
            </div>
            <div class="table-wrap">
                <table>
                    <thead><tr><th>Status</th><th>Nama</th><th>Command</th><th>PID</th><th>Aksi</th></tr></thead>
                    <tbody id="tbody-bots"><tr><td colspan="5" class="empty">Memuat...</td></tr></tbody>
                </table>
            </div>
        </div>

        <div id="page-deploy" class="page">
            <div class="header"><h1>Deploy Bot</h1></div>
            <div class="alert-error" id="deploy-error"></div>
            <div class="alert-ok" id="deploy-ok"></div>
            <p style="color:var(--text2); margin-bottom: 24px; font-size:14px;">Upload ZIP bot kamu. requirements.txt akan diinstall otomatis, file session lama dipertahankan.</p>
            <div class="deploy-box">
                <form id="deployForm" autocomplete="off">
                    <input type="hidden" name="_csrf" value="{{ csrf }}">
                    <div class="form-group">
                        <label>NAMA BOT <span>*</span></label>
                        <input type="text" name="name" placeholder="contoh: bot-telegram-1" required maxlength="40" pattern="[A-Za-z0-9._-]+">
                        <small>Huruf, angka, titik, garis bawah, tanda hubung. Maks 40 karakter.</small>
                    </div>
                    <div class="form-group">
                        <label>COMMAND <span>*</span></label>
                        <input type="text" name="command" value="python3 main.py" required>
                        <small>Perintah untuk menjalankan bot setelah deploy.</small>
                    </div>
                    <div class="form-group">
                        <label>FILE ZIP <span>*</span></label>
                        <div class="drop-zone" id="dropZone">
                            <input type="file" name="zipfile" id="zipInput" accept=".zip,application/zip" required>
                            <svg viewBox="0 0 24 24"><path d="M19,9H15V3H9V9H5L12,16L19,9M5,18V20H19V18H5Z" /></svg>
                            <h3 id="dropText">Drop file ZIP di sini</h3>
                            <p>atau klik untuk browse</p>
                            <div class="file-name-display" id="fileName"></div>
                        </div>
                        <small>ZIP harus mengandung main.py di root folder.</small>
                    </div>
                    <button type="submit" class="btn btn-primary" id="deployBtn" style="width:100%; padding:16px; font-size:15px; margin-top:10px;">🚀 Deploy Bot</button>
                </form>
            </div>
        </div>

        <div id="page-files" class="page">
            <div class="header"><h1>File Manager</h1></div>
            <div class="fm-layout">
                <div class="fm-sidebar" id="fm-bot-list"><div style="color:var(--text2); font-size:11px; font-weight:700; letter-spacing:1px; margin-bottom:15px;">SELECT BOT</div></div>
                <div class="fm-main">
                    <div class="fm-toolbar">
                        <div class="fm-path" id="fm-current-path">/ Pilih bot</div>
                        <div style="display:flex; gap:10px;">
                            <button class="btn btn-primary" onclick="FM.up()" id="btn-up" style="display:none; padding:8px 12px;">↑ Up</button>
                            <button class="btn btn-green" onclick="FM.newFile()" id="btn-new-file" style="display:none; padding:8px 12px;">+ New File</button>
                        </div>
                    </div>
                    <div class="fm-files" id="fm-file-list"><div class="empty">Pilih bot untuk melihat file</div></div>
                </div>
            </div>
        </div>
    </div>

    <div class="bottom-nav">
        <div class="bottom-nav-item active" id="nav-monitor-mobile" onclick="showPage('monitor', document.getElementById('nav-monitor-desktop'), 'nav-monitor-mobile')">
            <svg viewBox="0 0 24 24"><path d="M21,16H3V4H21M21,2H3C1.89,2 1,2.89 1,4V16A2,2 0 0,0 3,18H10V20H8V22H16V20H14V18H21A2,2 0 0,0 23,16V4C23,2.89 22.1,2 21,2Z" /></svg>
            Monitor
        </div>
        <div class="bottom-nav-item" id="nav-bots-mobile" onclick="showPage('bots', document.getElementById('nav-bots-desktop'), 'nav-bots-mobile')">
            <svg viewBox="0 0 24 24"><path d="M12,2A2,2 0 0,1 14,4C14,4.74 13.6,5.39 13,5.73V7H14A7,7 0 0,1 21,14H22A1,1 0 0,1 23,15V18A1,1 0 0,1 22,19H21V20A2,2 0 0,1 19,22H5A2,2 0 0,1 3,20V19H2A1,1 0 0,1 1,18V15A1,1 0 0,1 2,14H3A7,7 0 0,1 10,7H11V5.73C10.4,5.39 10,4.74 10,4A2,2 0 0,1 12,2M7.5,13A2.5,2.5 0 0,0 5,15.5A2.5,2.5 0 0,0 7.5,18A2.5,2.5 0 0,0 10,15.5A2.5,2.5 0 0,0 7.5,13M16.5,13A2.5,2.5 0 0,0 14,15.5A2.5,2.5 0 0,0 16.5,18A2.5,2.5 0 0,0 19,15.5A2.5,2.5 0 0,0 16.5,13Z" /></svg>
            Bots
        </div>
        <div class="bottom-nav-item" id="nav-deploy-mobile" onclick="showPage('deploy', document.getElementById('nav-deploy-desktop'), 'nav-deploy-mobile')">
            <svg viewBox="0 0 24 24"><path d="M19,9H15V3H9V9H5L12,16L19,9M5,18V20H19V18H5Z" /></svg>
            Deploy
        </div>
        <div class="bottom-nav-item" id="nav-files-mobile" onclick="showPage('files', document.getElementById('nav-files-desktop'), 'nav-files-mobile'); FM.open();">
            <svg viewBox="0 0 24 24"><path d="M10,4H4C2.89,4 2,4.89 2,6V18A2,2 0 0,0 4,20H20A2,2 0 0,0 22,18V8C22,6.89 21.1,6 20,6H12L10,4Z" /></svg>
            Files
        </div>
    </div>

    <div class="log-modal" id="log-modal">
        <div class="log-box">
            <div class="editor-header">
                <h3 id="log-title">Logs</h3>
                <div style="display:flex; gap:8px;">
                    <button class="btn-files" onclick="LOGS.clear()">🧹 Clear</button>
                    <button class="btn-stop" onclick="LOGS.close()">✕ Close</button>
                </div>
            </div>
            <div style="padding: 15px 20px 0 20px;">
                <div class="log-analysis" id="log-analysis"></div>
            </div>
            <div class="log-content" id="log-content"></div>
        </div>
    </div>

    <div class="editor-modal" id="editor-modal">
        <div class="editor-box">
            <div class="editor-header">
                <h3 id="editor-title">Edit File</h3>
                <button class="btn-stop" onclick="EDITOR.close()">✕ Close</button>
            </div>
            <textarea class="editor-textarea" id="editor-code" spellcheck="false"></textarea>
            <div class="editor-footer"><button class="btn btn-green" onclick="EDITOR.save()">💾 Save File</button></div>
        </div>
    </div>

    <script>
    "use strict";

    const CSRF = document.querySelector('meta[name="csrf-token"]').content;
    const $ = (id) => document.getElementById(id);

    async function api(path, opts = {}) {
        opts.credentials = 'same-origin';
        opts.headers = Object.assign({ 'X-CSRF-Token': CSRF }, opts.headers || {});
        const res = await fetch(path, opts);
        let data = null;
        try { data = await res.json(); } catch (e) { data = null; }
        if (!res.ok || (data && data.ok === false)) {
            throw new Error((data && data.error) || ('HTTP ' + res.status));
        }
        return data || {};
    }

    const encPath = (p) => String(p).split('/').filter(Boolean).map(encodeURIComponent).join('/');
    const enc = (s) => encodeURIComponent(s);
    const kb = (b) => (b / 1024).toFixed(1);

    function toast(msg, kind) {
        const el = document.createElement('div');
        el.className = 'toast ' + (kind || '');
        el.textContent = msg;
        $('toasts').appendChild(el);
        setTimeout(() => el.remove(), 4000);
    }

    function showPage(pageId, elDesktop, elMobile) {
        document.querySelectorAll('.page').forEach((p) => p.classList.remove('active'));
        const page = $('page-' + pageId);
        if (page) page.classList.add('active');
        if (elDesktop) {
            document.querySelectorAll('.menu li').forEach((li) => li.classList.remove('active'));
            elDesktop.classList.add('active');
        }
        if (elMobile) {
            document.querySelectorAll('.bottom-nav-item').forEach((li) => li.classList.remove('active'));
            const nav = $(elMobile);
            if (nav) nav.classList.add('active');
        }
    }

    // ---------------------------- STATS ----------------------------
    const STATS = {
        async tick() {
            try {
                const s = await api('/api/stats');
                $('stat-cpu').textContent = s.cpu + '%';
                $('bar-cpu').style.width = s.cpu + '%';
                $('stat-ram').textContent = s.ram + '%';
                $('bar-ram').style.width = s.ram + '%';
                $('stat-disk').textContent = s.disk + '%';
                $('bar-disk').style.width = s.disk + '%';
                $('stat-net').textContent = '↓' + kb(s.net_in) + ' ↑' + kb(s.net_out) + ' KB/s';
            } catch (e) { /* diamkan */ }
        },
        start() { this.tick(); setInterval(() => this.tick(), 2000); }
    };

    // ---------------------------- BOTS ----------------------------
    const BOTS = {
        cache: [],
        busy: new Set(),

        row(bot, target) {
            const tr = document.createElement('tr');

            const tdStatus = document.createElement('td');
            const badge = document.createElement('span');
            badge.className = 'badge ' + (bot.running ? 'badge-run' : 'badge-stop');
            badge.textContent = bot.running ? 'running' : 'stopped';
            tdStatus.appendChild(badge);
            tr.appendChild(tdStatus);

            const tdName = document.createElement('td');
            tdName.style.fontWeight = 'bold';
            tdName.textContent = bot.name;
            tr.appendChild(tdName);

            const tdCmd = document.createElement('td');
            tdCmd.className = 'mono';
            tdCmd.textContent = bot.command;
            tr.appendChild(tdCmd);

            const tdPid = document.createElement('td');
            tdPid.className = 'mono';
            tdPid.textContent = bot.pid || '-';
            tr.appendChild(tdPid);

            const tdAct = document.createElement('td');
            tdAct.className = 'actions';
            const disabled = this.busy.has(bot.name);

            const btnToggle = document.createElement('button');
            btnToggle.className = 'btn-toggle ' + (bot.running ? 'stop' : 'start');
            btnToggle.textContent = bot.running ? '■ Stop' : '▶ Start';
            btnToggle.disabled = disabled;
            btnToggle.addEventListener('click', () => {
                this.act(bot.name, bot.running ? 'stop' : 'run');
            });
            tdAct.appendChild(btnToggle);

            const btnRestart = document.createElement('button');
            btnRestart.className = 'btn-restart';
            btnRestart.title = 'Restart';
            btnRestart.textContent = '↻';
            btnRestart.disabled = disabled;
            btnRestart.addEventListener('click', () => this.act(bot.name, 'restart'));
            tdAct.appendChild(btnRestart);

            const btnLog = document.createElement('button');
            btnLog.className = 'btn-log';
            btnLog.textContent = 'Log';
            btnLog.addEventListener('click', () => LOGS.open(bot.name));
            tdAct.appendChild(btnLog);

            const btnFiles = document.createElement('button');
            btnFiles.className = 'btn-files';
            btnFiles.textContent = 'Files';
            btnFiles.addEventListener('click', () => {
                showPage('files', $('nav-files-desktop'), $('nav-files-mobile'));
                FM.open(bot.name);
            });
            tdAct.appendChild(btnFiles);

            const btnDel = document.createElement('button');
            btnDel.className = 'btn-delete';
            btnDel.title = 'Hapus';
            btnDel.textContent = '🗑️';
            btnDel.disabled = disabled;
            btnDel.addEventListener('click', () => this.remove(bot.name));
            tdAct.appendChild(btnDel);

            tr.appendChild(tdAct);
            if (target) target.appendChild(tr);
            return tr;
        },

        render() {
            ['tbody-monitor', 'tbody-bots'].forEach((id) => {
                const body = $(id);
                if (!body) return;
                body.innerHTML = '';
                if (!this.cache.length) {
                    const tr = document.createElement('tr');
                    const td = document.createElement('td');
                    td.colSpan = 5;
                    td.className = 'empty';
                    td.textContent = 'Belum ada bot yang di-deploy.';
                    tr.appendChild(td);
                    body.appendChild(tr);
                    return;
                }
                this.cache.forEach((bot) => this.row(bot, body));
            });
        },

        async refresh(notify) {
            try {
                const data = await api('/api/bots');
                this.cache = data.bots || [];
                this.render();
                if (notify) toast('Daftar bot diperbarui', 'ok');
            } catch (e) {
                if (notify) toast('Gagal memuat bot: ' + e.message, 'err');
            }
        },

        async act(name, action) {
            this.busy.add(name);
            this.render();
            try {
                await api('/api/bots/' + enc(name) + '/' + action, { method: 'POST' });
                toast(name + ': ' + action + ' berhasil', 'ok');
            } catch (e) {
                toast(name + ': ' + e.message, 'err');
            } finally {
                this.busy.delete(name);
                await this.refresh();
            }
        },

        async remove(name) {
            if (!confirm('Yakin ingin menghapus bot ' + name + '?')) return;
            this.busy.add(name);
            this.render();
            try {
                await api('/api/bots/' + enc(name), { method: 'DELETE' });
                toast(name + ' dihapus', 'ok');
            } catch (e) {
                toast('Hapus gagal: ' + e.message, 'err');
            } finally {
                this.busy.delete(name);
                await this.refresh();
            }
        },

        start() { this.refresh(); setInterval(() => this.refresh(), 6000); }
    };

    // ---------------------------- DEPLOY ----------------------------
    const DEPLOY = {
        init() {
            const zone = $('dropZone');
            const input = $('zipInput');
            const nameBox = $('fileName');
            const label = $('dropText');
            const err = $('deploy-error');
            const ok = $('deploy-ok');

            const show = (file) => {
                if (!file) return;
                nameBox.textContent = '📦 ' + file.name;
                label.textContent = 'File terpilih';
            };

            input.addEventListener('change', () => show(input.files[0]));

            ['dragenter', 'dragover', 'dragleave', 'drop'].forEach((ev) => {
                zone.addEventListener(ev, (e) => { e.preventDefault(); e.stopPropagation(); });
            });
            ['dragenter', 'dragover'].forEach((ev) =>
                zone.addEventListener(ev, () => zone.classList.add('dragover')));
            ['dragleave', 'drop'].forEach((ev) =>
                zone.addEventListener(ev, () => zone.classList.remove('dragover')));

            zone.addEventListener('drop', (e) => {
                const files = e.dataTransfer.files;
                if (!files || !files.length) return;
                const dt = new DataTransfer();
                dt.items.add(files[0]);
                input.files = dt.files;
                show(files[0]);
            });

            $('deployForm').addEventListener('submit', async (e) => {
                e.preventDefault();
                err.style.display = 'none';
                ok.style.display = 'none';
                const form = e.target;
                const btn = $('deployBtn');

                if (!input.files.length) {
                    err.textContent = '❌ File ZIP belum dipilih.';
                    err.style.display = 'block';
                    return;
                }

                btn.disabled = true;
                btn.textContent = '⏳ Mengunggah...';
                try {
                    const res = await fetch('/upload', {
                        method: 'POST',
                        body: new FormData(form),
                        credentials: 'same-origin',
                        headers: { 'X-CSRF-Token': CSRF }
                    });
                    const data = await res.json().catch(() => ({ ok: false, error: 'Respons tidak valid' }));
                    if (!res.ok || !data.ok) throw new Error(data.error || ('HTTP ' + res.status));

                    form.reset();
                    nameBox.textContent = '';
                    label.textContent = 'Drop file ZIP di sini';
                    ok.textContent = '✅ Bot "' + data.name + '" berhasil di-upload. Tekan Start di tabel bawah, atau Edit lewat menu Files.';
                    ok.style.display = 'block';

                    await BOTS.refresh();
                    showPage('monitor', $('nav-monitor-desktop'), $('nav-monitor-mobile'));

                    const wrap = document.querySelector('#page-monitor .table-wrap');
                    if (wrap) wrap.scrollIntoView({ behavior: 'smooth', block: 'end' });

                    toast('Deploy berhasil: ' + data.name, 'ok');
                } catch (ex) {
                    err.textContent = '❌ Gagal deploy:\n' + ex.message;
                    err.style.display = 'block';
                } finally {
                    btn.disabled = false;
                    btn.textContent = '🚀 Deploy Bot';
                }
            });
        }
    };

    // ---------------------------- FILE MANAGER ----------------------------
    const FM = {
        bot: '',
        path: '',

        async open(preselect) {
            const list = $('fm-bot-list');
            list.innerHTML = '<div style="color:var(--text2); font-size:11px; font-weight:700; letter-spacing:1px; margin-bottom:15px;">SELECT BOT</div>';
            try {
                const data = await api('/api/bots');
                (data.bots || []).forEach((bot) => {
                    const item = document.createElement('div');
                    item.className = 'fm-bot-item';
                    item.textContent = '🤖 ' + bot.name;
                    item.addEventListener('click', () => this.load(bot.name, '', item));
                    list.appendChild(item);
                    if (preselect && preselect === bot.name) item.click();
                });
            } catch (e) {
                list.innerHTML += '<div class="empty">Gagal memuat bot</div>';
            }
        },

        async load(bot, path, el) {
            this.bot = bot;
            this.path = path;
            if (el) {
                document.querySelectorAll('.fm-bot-item').forEach((i) => i.classList.remove('active'));
                el.classList.add('active');
            }
            $('fm-current-path').textContent = '/ ' + bot + (path ? ' / ' + path : '');
            $('btn-new-file').style.display = 'inline-flex';
            $('btn-up').style.display = path ? 'inline-flex' : 'none';

            const box = $('fm-file-list');
            box.innerHTML = '<div class="empty">Memuat file...</div>';
            try {
                const res = await fetch('/api/files/' + enc(bot) + '?path=' + encPath(path), {
                    credentials: 'same-origin'
                });
                const data = await res.json();
                if (!res.ok || data.ok === false) throw new Error(data.error || ('HTTP ' + res.status));
                this.render(Array.isArray(data.files) ? data.files : []);
            } catch (e) {
                box.innerHTML = '';
                const d = document.createElement('div');
                d.className = 'empty';
                d.textContent = 'Gagal memuat file: ' + e.message;
                box.appendChild(d);
            }
        },

        render(files) {
            const box = $('fm-file-list');
            box.innerHTML = '';
            if (!files.length) {
                const d = document.createElement('div');
                d.className = 'empty';
                d.textContent = 'Folder kosong.';
                box.appendChild(d);
                return;
            }
            files.forEach((f) => {
                const isDir = f.type === 'dir';
                const row = document.createElement('div');
                row.className = 'fm-item';

                const name = document.createElement('div');
                name.className = 'fm-item-name';
                name.textContent = (isDir ? '📁 ' : '📄 ') + f.name;
                name.addEventListener('click', () => this.enter(f));
                row.appendChild(name);

                const act = document.createElement('div');
                act.className = 'fm-item-act';

                const btnOpen = document.createElement('button');
                btnOpen.className = 'btn btn-primary';
                btnOpen.textContent = isDir ? 'Buka' : 'Edit';
                btnOpen.addEventListener('click', () => this.enter(f));
                act.appendChild(btnOpen);

                const btnDel = document.createElement('button');
                btnDel.className = 'btn-stop';
                btnDel.textContent = 'Hapus';
                btnDel.addEventListener('click', () => this.remove(f));
                act.appendChild(btnDel);

                row.appendChild(act);
                box.appendChild(row);
            });
        },

        enter(f) {
            if (f.type === 'dir') this.load(this.bot, f.path, null);
            else EDITOR.open(f.path);
        },

        up() {
            const parts = this.path.split('/').filter(Boolean);
            parts.pop();
            this.load(this.bot, parts.join('/'), null);
        },

        async remove(f) {
            if (!confirm('Hapus ' + f.path + ' ?')) return;
            try {
                await api('/api/delete/' + enc(this.bot) + '/' + encPath(f.path), { method: 'DELETE' });
                toast('Terhapus', 'ok');
            } catch (e) {
                toast('Gagal hapus: ' + e.message, 'err');
            }
            this.load(this.bot, this.path, null);
        },

        async newFile() {
            if (!this.bot) { toast('Pilih bot dulu', 'err'); return; }
            const rel = prompt('Nama file baru (boleh pakai folder, contoh: modules/extra.py):');
            if (!rel) return;
            EDITOR.open(rel.trim(), true);
        }
    };

    // ---------------------------- EDITOR ----------------------------
    const EDITOR = {
        file: '',

        async open(file, isNew) {
            this.file = file;
            $('editor-title').textContent = (isNew ? 'Baru: ' : 'Edit: ') + FM.bot + '/' + file;
            const area = $('editor-code');
            area.value = '';
            if (!isNew) {
                try {
                    const res = await fetch('/api/read/' + enc(FM.bot) + '/' + encPath(file), {
                        credentials: 'same-origin'
                    });
                    const text = await res.text();
                    if (!res.ok) throw new Error(text);
                    area.value = text;
                } catch (e) {
                    toast('Gagal baca file: ' + e.message, 'err');
                    return;
                }
            }
            const lines = Math.min(Math.max(area.value.split('\n').length, 8), 30);
            area.style.height = (lines * 22 + 40) + 'px';
            $('editor-modal').style.display = 'flex';
            area.focus();
        },

        close() {
            $('editor-modal').style.display = 'none';
            this.file = '';
        },

        async save() {
            if (!FM.bot || !this.file) return;
            try {
                await api('/api/save/' + enc(FM.bot) + '/' + encPath(this.file), {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ code: $('editor-code').value })
                });
                toast('File tersimpan', 'ok');
                this.close();
                FM.load(FM.bot, FM.path, null);
            } catch (e) {
                toast('Gagal simpan: ' + e.message, 'err');
            }
        }
    };

    // ---------------------------- LOGS ----------------------------
    const LOGS = {
        bot: '',
        timer: null,

        analyze(text) {
            const box = $('log-analysis');
            box.className = 'log-analysis';
            if (!text.trim()) {
                box.classList.add('warning');
                box.textContent = '⚠️ ANALISIS: Log kosong. Pastikan bot sudah di-Start atau periksa file session/konfigurasi.';
                box.style.display = 'block';
                return;
            }
            if (text.includes('the session already had an authorized user') || text.includes('Attempt 1 at new auth_key failed')) {
                box.classList.add('error');
                box.textContent = '🚨 ANALISIS: Session error / IP diblokir. Solusi: ganti Bot Token baru dan hapus file session.';
            } else if (text.includes('ModuleNotFoundError') || text.includes('ImportError')) {
                box.classList.add('error');
                box.textContent = '🚨 ANALISIS: Modul Python tidak ditemukan. Solusi: tambahkan nama modul ke requirements.txt lalu deploy ulang.';
            } else if (text.includes('SyntaxError') || text.includes('IndentationError')) {
                box.classList.add('error');
                box.textContent = '🚨 ANALISIS: Kode main.py error penulisan. Solusi: perbaiki file lewat Files, lalu Restart.';
            } else if (text.includes('FileNotFoundError')) {
                box.classList.add('error');
                box.textContent = '🚨 ANALISIS: Ada file yang dicari bot tapi tidak ada. Solusi: cek nama file di File Manager.';
            } else if (text.includes('Program is running')) {
                box.classList.add('success');
                box.textContent = '✅ ANALISIS: Normal. Bot berjalan dan siap menerima pesan.';
            } else {
                box.classList.add('warning');
                box.textContent = '⚠️ ANALISIS: Log belum dikenali. Baca manual teks di bawah.';
            }
            box.style.display = 'block';
        },

        async tick() {
            if (!this.bot) return;
            try {
                const res = await fetch('/api/logs/' + enc(this.bot), { credentials: 'same-origin' });
                const text = await res.text();
                const box = $('log-content');
                const stick = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
                box.textContent = text;
                if (stick) box.scrollTop = box.scrollHeight;
                this.analyze(text);
            } catch (e) {
                $('log-content').textContent = 'Gagal memuat log: ' + e.message;
            }
        },

        open(name) {
            this.bot = name;
            $('log-title').textContent = 'Logs: ' + name;
            $('log-content').textContent = 'Memuat log...';
            $('log-analysis').style.display = 'none';
            $('log-modal').style.display = 'flex';
            this.tick();
            clearInterval(this.timer);
            this.timer = setInterval(() => this.tick(), 2000);
        },

        async clear() {
            if (!this.bot) return;
            try {
                await api('/api/logs/' + enc(this.bot), { method: 'DELETE' });
                this.tick();
                toast('Log dibersihkan', 'ok');
            } catch (e) {
                toast('Gagal: ' + e.message, 'err');
            }
        },

        close() {
            clearInterval(this.timer);
            this.timer = null;
            this.bot = '';
            $('log-modal').style.display = 'none';
        }
    };

    document.addEventListener('keydown', (e) => {
        if (e.key !== 'Escape') return;
        if ($('log-modal').style.display === 'flex') LOGS.close();
        if ($('editor-modal').style.display === 'flex') EDITOR.close();
    });

    STATS.start();
    BOTS.start();
    DEPLOY.init();
    </script>
    {% endif %}
</body>
</html>
"""


# --------------------------------------------------------------------------
# Util
# --------------------------------------------------------------------------
def bot_dir(name: str) -> str:
    return os.path.abspath(os.path.join(BOTS_DIR, os.path.basename(name)))


def resolve_bot(raw: str) -> str | None:
    """Ubah nama dari URL/form menjadi nama folder yang benar-benar ada."""
    if not raw:
        return None
    for candidate in (secure_filename(raw), secure_filename(raw).lower()):
        if candidate and NAME_RE.match(candidate) and os.path.isdir(bot_dir(candidate)):
            return candidate
    return None


def safe_path(bot: str, rel: str = "") -> str:
    base = bot_dir(bot)
    full = os.path.abspath(os.path.join(base, rel or ""))
    if full != base and not full.startswith(base + os.sep):
        raise ValueError("path ilegal")
    return full


def scan_by_cwd(name: str) -> list[psutil.Process]:
    path = bot_dir(name)
    found = []
    for proc in psutil.process_iter(["pid", "cwd"]):
        try:
            if proc.info["cwd"] == path:
                found.append(proc)
        except (psutil.Error, OSError):
            continue
    return found


def pid_path(name: str) -> str:
    return os.path.join(bot_dir(name), ".pid")


def read_pid(name: str) -> int | None:
    try:
        with open(pid_path(name)) as fh:
            return int(fh.read().strip())
    except (OSError, ValueError):
        return None


def write_pid(name: str, pid: int) -> None:
    try:
        with open(pid_path(name), "w") as fh:
            fh.write(str(pid))
    except OSError:
        pass


def pid_alive(pid: int) -> bool:
    if not pid or not psutil.pid_exists(pid):
        return False
    try:
        proc = psutil.Process(pid)
        return proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


def is_running(name: str) -> bool:
    pid = read_pid(name)
    if pid_alive(pid):
        return True
    procs = scan_by_cwd(name)
    if procs:
        write_pid(name, procs[0].pid)
        return True
    if pid:
        try:
            os.remove(pid_path(name))
        except OSError:
            pass
    return False


def current_pid(name: str) -> str:
    pid = read_pid(name)
    if pid_alive(pid):
        return str(pid)
    procs = scan_by_cwd(name)
    return str(procs[0].pid) if procs else "-"


def read_command(name: str) -> str:
    path = os.path.join(bot_dir(name), ".command")
    try:
        with open(path, encoding="utf-8") as fh:
            cmd = fh.read().strip()
        return cmd or "python3 main.py"
    except OSError:
        return "python3 main.py"


def _signal_pid(pid: int, hard: bool) -> None:
    try:
        if os.name == "posix":
            sig = signal.SIGKILL if hard else signal.SIGTERM
            os.killpg(os.getpgid(pid), sig)
        else:
            proc = psutil.Process(pid)
            proc.kill() if hard else proc.terminate()
    except (ProcessLookupError, PermissionError, psutil.Error, OSError):
        pass


def kill_bot(name: str) -> None:
    with BOT_LOCK:
        pids = set()
        pid = read_pid(name)
        if pid:
            pids.add(pid)
        pids.update(p.pid for p in scan_by_cwd(name))
        pids = {p for p in pids if pid_alive(p)}
        if not pids:
            _cleanup_pid(name)
            return

        for p in pids:
            _signal_pid(p, False)

        deadline = time.time() + TERM_TIMEOUT
        while time.time() < deadline and any(pid_alive(p) for p in pids):
            time.sleep(0.2)

        for p in pids:
            if pid_alive(p):
                _signal_pid(p, True)
        time.sleep(0.2)
        _cleanup_pid(name)


def _cleanup_pid(name: str) -> None:
    try:
        os.remove(pid_path(name))
    except OSError:
        pass


def start_bot(name: str) -> tuple[bool, str]:
    """Return (ok, pesan)."""
    with BOT_LOCK:
        path = bot_dir(name)
        if not os.path.isdir(path):
            return False, "folder bot tidak ditemukan"
        if is_running(name):
            return True, "sudah berjalan"

        cmd = read_command(name)
        if cmd.startswith("python3 main.py") and not os.path.isfile(os.path.join(path, "main.py")):
            return False, "main.py tidak ditemukan di folder bot"

        try:
            argv = shlex.split(cmd) or ["python3", "main.py"]
        except ValueError:
            return False, "command tidak valid"

        env = dict(os.environ)
        env["PYTHONUNBUFFERED"] = "1"
        log_path = os.path.join(path, "bot.log")

        try:
            log = open(log_path, "ab")
        except OSError as exc:
            return False, f"tidak bisa membuka log: {exc}"

        try:
            proc = subprocess.Popen(
                argv,
                cwd=path,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=env,
                start_new_session=(os.name == "posix"),
            )
        except (OSError, ValueError) as exc:
            log.close()
            return False, f"gagal menjalankan: {exc}"
        finally:
            try:
                log.close()
            except OSError:
                pass

        write_pid(name, proc.pid)

    time.sleep(1.0)
    if proc.poll() is not None:
        tail = tail_file(os.path.join(bot_dir(name), "bot.log"), 2000).strip()
        return False, "proses langsung berhenti. Log terakhir:\n" + (tail or "(kosong)")
    return True, "berjalan"


def tail_file(path: str, limit: int = LOG_TAIL) -> str:
    if not os.path.isfile(path):
        return ""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - limit))
            return fh.read().decode("utf-8", "ignore")
    except OSError:
        return ""


def get_bots() -> list[dict]:
    bots = []
    try:
        names = sorted(os.listdir(BOTS_DIR))
    except OSError:
        return bots
    for name in names:
        if not os.path.isdir(bot_dir(name)):
            continue
        running = is_running(name)
        bots.append({
            "name": name,
            "running": running,
            "pid": current_pid(name) if running else "-",
            "command": read_command(name),
        })
    return bots


def net_speed() -> tuple[float, float]:
    global _net_prev
    try:
        io = psutil.net_io_counters()
    except (psutil.Error, OSError):
        return 0.0, 0.0
    now = time.time()
    with _net_lock:
        prev = _net_prev
        _net_prev = (io, now)
    if not prev:
        return 0.0, 0.0
    span = max(now - prev[1], 0.001)
    return (io.bytes_recv - prev[0].bytes_recv) / span, (io.bytes_sent - prev[0].bytes_sent) / span


def get_csrf() -> str:
    if not session.get("csrf"):
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


def render_page(**kw) -> str:
    return render_template_string(
        HTML,
        csrf=get_csrf(),
        os_name=f"{os.uname().sysname} {os.uname().release}" if hasattr(os, "uname") else os.name,
        **kw,
    )


def api_guard(f):
    @wraps(f)
    def wrap(*args, **kwargs):
        if not session.get("logged_in"):
            return jsonify({"ok": False, "error": "belum login"}), 401
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            token = request.headers.get("X-CSRF-Token") or request.form.get("_csrf") or ""
            if not token or not secrets.compare_digest(token, session.get("csrf", "")):
                return jsonify({"ok": False, "error": "token CSRF tidak valid"}), 403
        return f(*args, **kwargs)
    return wrap


def page_guard(f):
    @wraps(f)
    def wrap(*args, **kwargs):
        if not session.get("logged_in"):
            return redirect(url_for("index"))
        return f(*args, **kwargs)
    return wrap


# --------------------------------------------------------------------------
# Route: sesi
# --------------------------------------------------------------------------
def _login_fails(ip: str) -> int:
    now = time.time()
    with LOGIN_LOCK:
        stamps = [t for t in _LOGIN_FAILS.get(ip, []) if now - t < LOGIN_WINDOW]
        _LOGIN_FAILS[ip] = stamps
        return len(stamps)


def _login_fail(ip: str) -> None:
    with LOGIN_LOCK:
        _LOGIN_FAILS.setdefault(ip, []).append(time.time())


@app.route("/login", methods=["POST"])
def login():
    ip = request.remote_addr or "?"
    if _login_fails(ip) >= LOGIN_MAX_TRIES:
        return render_page(error="Terlalu banyak percobaan. Tunggu beberapa menit.", bots=[])

    token = request.form.get("_csrf", "")
    if not token or not secrets.compare_digest(token, session.get("csrf", "")):
        return render_page(error="Sesi kedaluwarsa, coba lagi.", bots=[])

    if request.form.get("username", "") == APP_USER and request.form.get("password", "") == APP_PASS:
        session.clear()
        session["logged_in"] = True
        session.permanent = True
        get_csrf()
        with LOGIN_LOCK:
            _LOGIN_FAILS.pop(ip, None)
        return redirect(url_for("index"))

    _login_fail(ip)
    return render_page(error="Username atau password salah", bots=[])


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/")
def index():
    if not session.get("logged_in"):
        get_csrf()
        return render_page(bots=[])
    return render_page(bots=get_bots())


# --------------------------------------------------------------------------
# Route: deploy
# --------------------------------------------------------------------------
@app.route("/upload", methods=["POST"])
@api_guard
def upload():
    raw_name = (request.form.get("name") or "").strip()
    command = (request.form.get("command") or "python3 main.py").strip().replace("\n", " ")

    if not raw_name:
        return jsonify({"ok": False, "error": "Nama bot wajib diisi"}), 400

    name = secure_filename(raw_name).lower()
    if not NAME_RE.match(name):
        return jsonify({"ok": False, "error": "Nama bot hanya huruf, angka, titik, garis bawah, tanda hubung (maks 40)"}), 400

    upload_file = request.files.get("zipfile")
    if not upload_file or not upload_file.filename:
        return jsonify({"ok": False, "error": "File ZIP belum dipilih"}), 400
    if not upload_file.filename.lower().endswith(".zip"):
        return jsonify({"ok": False, "error": "File harus .zip"}), 400

    bot_path = bot_dir(name)
    os.makedirs(bot_path, exist_ok=True)

    session_dir = os.path.join(bot_path, "FILE_PO", "session", "bot")
    tmp_zip = os.path.join(bot_path, "_upload.zip")

    kill_bot(name)
    try:
        upload_file.save(tmp_zip)

        try:
            with zipfile.ZipFile(tmp_zip) as zf:
                members = zf.infolist()
                total = sum(m.file_size for m in members)
                if total > MAX_UNZIP:
                    return jsonify({"ok": False, "error": "Isi ZIP terlalu besar setelah diekstrak"}), 400
                for member in members:
                    target = os.path.realpath(os.path.join(bot_path, member.filename))
                    if target != os.path.realpath(bot_path) and not target.startswith(os.path.realpath(bot_path) + os.sep):
                        return jsonify({"ok": False, "error": "ZIP berisi path berbahaya: " + member.filename}), 400
                zf.extractall(bot_path)
        except zipfile.BadZipFile:
            return jsonify({"ok": False, "error": "File ZIP rusak"}), 400

        if not os.path.isfile(os.path.join(bot_path, "main.py")):
            subs = [d for d in os.listdir(bot_path) if os.path.isdir(os.path.join(bot_path, d))]
            if len(subs) == 1:
                inner = os.path.join(bot_path, subs[0])
                for item in os.listdir(inner):
                    shutil.move(os.path.join(inner, item), bot_path)
                shutil.rmtree(inner, ignore_errors=True)

        if not os.path.isfile(os.path.join(bot_path, "main.py")):
            return jsonify({"ok": False, "error": "main.py tidak ada di root ZIP"}), 400

        with open(os.path.join(bot_path, ".command"), "w", encoding="utf-8") as fh:
            fh.write(command or "python3 main.py")

        if os.path.isdir(session_dir):
            shutil.rmtree(session_dir, ignore_errors=True)

        req = os.path.join(bot_path, "requirements.txt")
        if os.path.isfile(req):
            try:
                proc = subprocess.run(
                    [sys.executable, "-m", "pip", "install", "-r", req, "--break-system-packages"],
                    cwd=bot_path,
                    capture_output=True,
                    text=True,
                    timeout=600,
                )
                if proc.returncode != 0:
                    with open(os.path.join(bot_path, "bot.log"), "a", encoding="utf-8") as fh:
                        fh.write("\n=== pip install gagal ===\n" + (proc.stderr or "")[-4000:] + "\n")
            except subprocess.TimeoutExpired:
                pass

        with open(os.devnull, "w") as _null:
            pass

        return jsonify({"ok": True, "name": name})
    finally:
        if os.path.exists(tmp_zip):
            try:
                os.remove(tmp_zip)
            except OSError:
                pass


# --------------------------------------------------------------------------
# Route: aksi bot
# --------------------------------------------------------------------------
@app.route("/api/bots")
@api_guard
def api_bots():
    return jsonify({"ok": True, "bots": get_bots()})


@app.route("/api/bots/<name>/<action>", methods=["POST"])
@api_guard
def api_bot_action(name, action):
    bot = resolve_bot(name)
    if not bot:
        return jsonify({"ok": False, "error": "bot tidak ditemukan"}), 404

    if action == "run":
        ok, msg = start_bot(bot)
        if not ok:
            return jsonify({"ok": False, "error": msg}), 500
        return jsonify({"ok": True})

    if action == "stop":
        kill_bot(bot)
        return jsonify({"ok": True})

    if action == "restart":
        kill_bot(bot)
        ok, msg = start_bot(bot)
        if not ok:
            return jsonify({"ok": False, "error": msg}), 500
        return jsonify({"ok": True})

    return jsonify({"ok": False, "error": "aksi tidak dikenal"}), 400


@app.route("/api/bots/<name>", methods=["DELETE"])
@api_guard
def api_delete_bot(name):
    bot = resolve_bot(name)
    if not bot:
        return jsonify({"ok": False, "error": "bot tidak ditemukan"}), 404
    kill_bot(bot)
    shutil.rmtree(bot_dir(bot), ignore_errors=True)
    return jsonify({"ok": True})


# --------------------------------------------------------------------------
# Route: statistik
# --------------------------------------------------------------------------
@app.route("/api/stats")
@api_guard
def api_stats():
    try:
        disk = psutil.disk_usage(os.path.abspath(os.sep)).percent
    except (psutil.Error, OSError):
        disk = 0.0
    down, up = net_speed()
    return jsonify({
        "ok": True,
        "cpu": psutil.cpu_percent(interval=None),
        "ram": psutil.virtual_memory().percent,
        "disk": disk,
        "net_in": down,
        "net_out": up,
    })


# --------------------------------------------------------------------------
# Route: file manager
# --------------------------------------------------------------------------
@app.route("/api/files/<name>")
@api_guard
def api_files(name):
    bot = resolve_bot(name)
    if not bot:
        return jsonify({"ok": False, "error": "bot tidak ditemukan"}), 404
    rel = request.args.get("path", "")
    try:
        target = safe_path(bot, rel)
    except ValueError:
        return jsonify({"ok": False, "error": "path ilegal"}), 400

    if not os.path.exists(target):
        return jsonify({"ok": True, "files": []})
    if os.path.isfile(target):
        return jsonify({"ok": True, "files": [{
            "name": os.path.basename(target),
            "type": "file",
            "path": rel,
        }]})

    items = []
    try:
        entries = sorted(os.listdir(target))
    except OSError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500

    for entry in entries:
        if entry in (".pid", "_upload.zip"):
            continue
        full = os.path.join(target, entry)
        items.append({
            "name": entry,
            "type": "dir" if os.path.isdir(full) else "file",
            "path": f"{rel}/{entry}" if rel else entry,
        })
    return jsonify({"ok": True, "files": items})


@app.route("/api/read/<name>/<path:filename>")
@api_guard
def api_read(name, filename):
    bot = resolve_bot(name)
    if not bot:
        return "bot tidak ditemukan", 404
    try:
        target = safe_path(bot, filename)
    except ValueError:
        return "path ilegal", 400
    if not os.path.isfile(target):
        return "file tidak ditemukan", 404
    try:
        with open(target, encoding="utf-8", errors="strict") as fh:
            return fh.read()
    except UnicodeDecodeError:
        return "file biner, tidak bisa diedit sebagai teks"
    except OSError as exc:
        return f"gagal baca: {exc}", 500


@app.route("/api/save/<name>/<path:filename>", methods=["POST"])
@api_guard
def api_save(name, filename):
    bot = resolve_bot(name)
    if not bot:
        return jsonify({"ok": False, "error": "bot tidak ditemukan"}), 404
    try:
        target = safe_path(bot, filename)
    except ValueError:
        return jsonify({"ok": False, "error": "path ilegal"}), 400

    payload = request.get_json(silent=True) or {}
    code = payload.get("code")
    if not isinstance(code, str):
        return jsonify({"ok": False, "error": "payload code tidak valid"}), 400
    if os.path.isdir(target):
        return jsonify({"ok": False, "error": "target adalah folder"}), 400

    try:
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(code)
    except OSError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify({"ok": True})


@app.route("/api/delete/<name>/<path:filename>", methods=["DELETE"])
@api_guard
def api_delete_file(name, filename):
    bot = resolve_bot(name)
    if not bot:
        return jsonify({"ok": False, "error": "bot tidak ditemukan"}), 404
    try:
        target = safe_path(bot, filename)
    except ValueError:
        return jsonify({"ok": False, "error": "path ilegal"}), 400
    if target == bot_dir(bot):
        return jsonify({"ok": False, "error": "tidak bisa hapus root bot"}), 400
    if os.path.isdir(target):
        shutil.rmtree(target, ignore_errors=True)
    elif os.path.isfile(target):
        try:
            os.remove(target)
        except OSError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 500
    else:
        return jsonify({"ok": False, "error": "tidak ditemukan"}), 404
    return jsonify({"ok": True})


# --------------------------------------------------------------------------
# Route: log
# --------------------------------------------------------------------------
@app.route("/api/logs/<name>", methods=["GET", "DELETE"])
@api_guard
def api_logs(name):
    bot = resolve_bot(name)
    if not bot:
        return "bot tidak ditemukan", 404
    log_file = os.path.join(bot_dir(bot), "bot.log")

    if request.method == "DELETE":
        try:
            open(log_file, "w", encoding="utf-8").close()
        except OSError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 500
        return jsonify({"ok": True})

    return tail_file(log_file) or "Belum ada log."


# --------------------------------------------------------------------------
# Error handler & startup
# --------------------------------------------------------------------------
@app.errorhandler(413)
def too_large(_):
    return jsonify({"ok": False, "error": "File terlalu besar (maks 128 MB)"}), 413


@app.errorhandler(404)
def not_found(_):
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "tidak ditemukan"}), 404
    return redirect(url_for("index"))


@app.errorhandler(500)
def server_error(exc):
    app.logger.exception("internal error: %s", exc)
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "kesalahan internal server"}), 500
    return render_page(bots=[], error="Kesalahan internal server"), 500


@app.after_request
def security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    return resp


def _reap_orphans() -> None:
    """Bersihkan .pid basi saat panel start."""
    for name in os.listdir(BOTS_DIR):
        if os.path.isdir(bot_dir(name)) and not is_running(name):
            _cleanup_pid(name)


if __name__ == "__main__":
    _reap_orphans()
    app.run(host="0.0.0.0", port=2121, threaded=True)
