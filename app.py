import os
import json
import time
import smtplib
import threading
import subprocess
from datetime import datetime
from email.header import Header
from email.mime.text import MIMEText
from flask_sqlalchemy import SQLAlchemy
from flask import Flask, render_template, request, jsonify

app = Flask(__name__)
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///monitors.db'
db = SQLAlchemy(app)

class Monitor(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    pid = db.Column(db.String(20), nullable=False)
    ssh_name = db.Column(db.String(50))
    is_active = db.Column(db.Boolean, default=True)
    last_check = db.Column(db.DateTime, default=datetime.now)
    created_at = db.Column(db.DateTime, default=datetime.now)
    start_time = db.Column(db.DateTime, default=datetime.now)

def load_config():
    try:
        with open('config.json', 'r') as f:
            return json.load(f)
    except Exception as e:
        print(f"[{datetime.now()}] Failed to load config: {e}")
        raise

def get_ssh_command(ssh_name):
    config = load_config()
    if ssh_name not in config["ssh_config"]:
        raise ValueError(f"SSH configuration '{ssh_name}' not found in config.json")
    ssh_config = config["ssh_config"][ssh_name]
    cmd = ["ssh", "-o", "StrictHostKeyChecking=no"]

    # Add proxy jump if configured
    if "proxy_jump" in ssh_config:
        proxy_config = config["ssh_config"][ssh_config["proxy_jump"]]
        proxy_jump = f"{proxy_config['user']}@{proxy_config['hostname']}"

        # Build proxy command with proper key file
        proxy_cmd = ["ssh", "-o", "StrictHostKeyChecking=no"]
        if "identity_file" in proxy_config:
            proxy_cmd.extend(["-i", proxy_config["identity_file"]])
        proxy_cmd.extend(["-p", str(proxy_config["port"])])
        proxy_cmd.extend(["-W", "%h:%p", proxy_jump])

        cmd.extend(["-o", f"ProxyCommand={' '.join(proxy_cmd)}"])

    # Add identity file and port
    cmd.extend([
        "-i", ssh_config["identity_file"],
        "-p", str(ssh_config["port"]),
        f"{ssh_config['user']}@{ssh_config['hostname']}"
    ])

    return cmd

def check_pid_alive(pid, ssh_name=None):
    try:
        if ssh_name:
            cmd = get_ssh_command(ssh_name) + ["ps", "-p", str(pid), ">/dev/null", "2>&1", "&&", "echo", "1", "||", "echo", "0"]
        else:
            cmd = ["ps", "-p", str(pid), ">/dev/null", "2>&1", "&&", "echo", "1", "||", "echo", "0"]

        result = subprocess.run(cmd, capture_output=True, text=True)
        is_alive = result.stdout.strip() == "1"

        print(f"[{datetime.now()}] PID {pid} is {'alive' if is_alive else 'not alive'}")
        return is_alive
    except Exception as e:
        print(f"[{datetime.now()}] Error checking pid {pid}: {str(e)}")
        return False

def send_email(config, subject, content):
    try:
        msg = MIMEText(content, 'plain', 'utf-8')
        msg['Subject'] = Header(subject, 'utf-8')
        msg['From'] = config['mail_config']['mail_sender']
        msg['To'] = ', '.join(config['mail_config']['mail_recver'])
        with smtplib.SMTP(config['mail_config']['mail_smtp_domain'], config['mail_config']['mail_smtp_port']) as server:
            server.starttls()
            server.login(config['mail_config']['mail_sender'], config['mail_config']['mail_passwd'])
            server.send_message(msg)
        print(f"[{datetime.now()}] Email sent successfully")
    except Exception as e:
        print(f"[{datetime.now()}]Failed to send email: {e}")

def monitor_thread():
    while True:
        with app.app_context():
            monitors = Monitor.query.filter_by(is_active=True).all()
            config = load_config()
            for monitor in monitors:
                is_alive = check_pid_alive(monitor.pid, monitor.ssh_name)
                monitor.last_check = datetime.now()
                if not is_alive:
                    location = f"远程服务器{monitor.ssh_name}" if monitor.ssh_name else "本地"
                    subject = f"警告：{location}上的进程{monitor.pid}已停止运行"
                    content = f"{location}上的进程{monitor.pid}已经停止运行，请检查！"
                    send_email(config, subject, content)
                    monitor.is_active = False
                    print(f"[{datetime.now()}] 进程 {monitor.pid} 已停止，设置 is_active=False")
                db.session.commit()
        time.sleep(60)  # Check every minute

@app.route('/')
def index():
    monitors = Monitor.query.all()
    config = load_config()
    ssh_names = list(config["ssh_config"].keys())
    return render_template('index.html', monitors=monitors, ssh_names=ssh_names)

@app.route('/add_monitor', methods=['POST'])
def add_monitor():
    data = request.json
    pid = data.get('pid')
    ssh_name = data.get('ssh_name')
    
    if not pid:
        return jsonify({'error': 'PID is required'}), 400
        
    try:
        # Validate PID
        int(pid)
    except ValueError:
        return jsonify({'error': 'Invalid PID format'}), 400
        
    try:
        # Check if process exists
        if not check_pid_alive(pid, ssh_name):
            location = f"远程服务器 {ssh_name}" if ssh_name else "本地"
            return jsonify({'error': f'在{location}上未找到进程 {pid}'}), 400
            
        # Check if already monitoring this PID
        existing = Monitor.query.filter_by(pid=pid, ssh_name=ssh_name, is_active=True).first()
        if existing:
            return jsonify({'error': '该进程已经在监控中'}), 400
            
        monitor = Monitor(pid=pid, ssh_name=ssh_name, start_time=datetime.now())
        db.session.add(monitor)
        db.session.commit()
        return jsonify({'message': '监控添加成功'})
    except Exception as e:
        print(f"[{datetime.now()}] Error adding monitor: {str(e)}")
        return jsonify({'error': f'添加监控失败: {str(e)}'}), 500

@app.route('/remove_monitor/<int:monitor_id>', methods=['POST'])
def remove_monitor(monitor_id):
    monitor = Monitor.query.get_or_404(monitor_id)
    monitor.is_active = False
    monitor.last_check = datetime.now()
    db.session.commit()
    print(f"[{datetime.now()}] 手动停止监控进程 {monitor.pid}，设置 is_active=False")
    return jsonify({'message': '监控已停止'})

@app.route('/delete_monitor/<int:monitor_id>', methods=['POST'])
def delete_monitor(monitor_id):
    monitor = Monitor.query.get_or_404(monitor_id)
    # Check if process is still running
    if check_pid_alive(monitor.pid, monitor.ssh_name):
        return jsonify({'error': '进程仍在运行，无法删除监控记录'}), 400
    # Delete the monitor record
    db.session.delete(monitor)
    db.session.commit()
    return jsonify({'message': '监控记录已删除'})

if __name__ == '__main__':
    with app.app_context():
        try:
            # 尝试创建所有表
            db.create_all()
            print("数据库表创建成功")
        except Exception as e:
            print(f"数据库初始化错误: {e}")
            # 如果出错，删除数据库文件并重新创建
            db_path = 'instance/monitors.db'
            if os.path.exists(db_path):
                os.remove(db_path)
                print("已删除旧的数据库文件")
            db.create_all()
            print("已重新创建数据库表")
    # Start monitoring thread
    thread = threading.Thread(target=monitor_thread, daemon=True)
    thread.start()
    # 禁用调试模式，避免请求被处理两次
    app.run(host='0.0.0.0', port=5000)
