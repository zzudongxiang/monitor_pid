#!/usr/bin/env python3

import sys
import time
import json
import smtplib
import argparse
import subprocess
from datetime import datetime
from email.header import Header
from email.mime.text import MIMEText

MONITOR_INTERVAL = 60

def load_config():
    global MONITOR_INTERVAL
    try:
        with open('config.json', 'r') as f:
            config = json.load(f)
            MONITOR_INTERVAL = config["system"]["monitor_interval"]
            return config
    except Exception as e:
        print(f"[{datetime.now()}] Failed to load config: {e}")
        raise

def get_ssh_command(ssh_name):
    config = load_config()
    if ssh_name not in config["ssh_config"]:
        raise ValueError(f"SSH configuration '{ssh_name}' not found in config.json")
    ssh_config = config["ssh_config"][ssh_name]
    
    cmd = ["ssh"]
    
    # Add proxy jump if configured
    if "proxy_jump" in ssh_config:
        proxy_config = config["ssh_config"][ssh_config["proxy_jump"]]
        proxy_jump = f"{proxy_config['user']}@{proxy_config['hostname']}:{proxy_config['port']}"
        cmd.extend(["-J", proxy_jump])
    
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
            cmd_prefix = get_ssh_command(ssh_name)
            check_cmd = cmd_prefix + [f'ps -p {pid} -o pid=']
        else:
            check_cmd = ['ps', '-p', str(pid), '-o', 'pid=']
        result = subprocess.run(check_cmd, capture_output=True, text=True)
        if result.returncode == 0 and result.stdout.strip():
            print(f"[{datetime.now()}] {ssh_name if ssh_name else 'localhost'} >> 进程{pid}存活")
            return True
        else:
            print(f"[{datetime.now()}] {ssh_name if ssh_name else 'localhost'} >> 进程{pid}不存在")
            return False
    except Exception as e:
        print(f"[{datetime.now()}] Error checking pid: {e}")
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

def validate_pid(pid, ssh_name=None):
    try:
        int_pid = int(pid)
        if int_pid <= 0:
            raise ValueError
    except Exception:
        print(f"[{datetime.now()}] 错误: PID {pid} 非法")
        sys.exit(1)
    if ssh_name:
        ssh_cmd = get_ssh_command(ssh_name)
        result = subprocess.run(ssh_cmd + [f'ps -p {pid} -o pid='], capture_output=True, text=True)
        if result.returncode != 0 or not result.stdout.strip():
            print(f"[{datetime.now()}] 错误: 远程服务器 {ssh_name} 上的进程 {pid} 不存在")
            sys.exit(1)
    else:
        result = subprocess.run(['ps', '-p', str(pid), '-o', 'pid='], capture_output=True, text=True)
        if result.returncode != 0 or not result.stdout.strip():
            print(f"[{datetime.now()}] 错误: 本地进程 {pid} 不存在")
            sys.exit(1)
    return str(pid)

def main():
    parser = argparse.ArgumentParser(description='监控指定PID进程并发送邮件通知')
    parser.add_argument('ssh_name', nargs='?', help='SSH配置名称')
    parser.add_argument('pid', help='要监控的进程PID')
    args = parser.parse_args()

    pid = validate_pid(args.pid, args.ssh_name)
    config = load_config()

    location = f"远程服务器{args.ssh_name}" if args.ssh_name else "本地"
    print(f"[{datetime.now()}] 开始监控{location}上的进程{pid}, 按Ctrl+C停止监控")

    try:
        while True:
            if not check_pid_alive(pid, args.ssh_name):
                print(f"[{datetime.now()}] {location}上的进程{pid}已停止运行")
                subject = f"警告：{location}上的进程{pid}已停止运行"
                content = f"{location}上的进程{pid}已经停止运行，请检查！"
                send_email(config, subject, content)
                break
            time.sleep(MONITOR_INTERVAL)
    except KeyboardInterrupt:
        print(f"\n[{datetime.now()}] 停止监控")
        sys.exit(0)

if __name__ == "__main__":
    main() 