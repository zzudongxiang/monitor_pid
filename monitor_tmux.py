#!/usr/bin/env python3

import sys
import time
import json
import smtplib
import logging
import argparse
import subprocess
from email.header import Header
from email.mime.text import MIMEText

MONITOR_INTERVAL = 60
NOTIFY_THRESHOLD = 3600

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    filename='tmux_monitor.log'
)

def load_config():
    global MONITOR_INTERVAL, NOTIFY_THRESHOLD
    try:
        with open('config.json', 'r') as f:
            config = json.load(f)
            MONITOR_INTERVAL = config["system"]["monitor_interval"]
            NOTIFY_THRESHOLD = config["system"]["notify_threshold"]
            return config
    except Exception as e:
        logging.error(f"Failed to load config: {e}")
        raise

def get_ssh_command(ssh_name):
    config = load_config()
    if ssh_name not in config["ssh_config"]:
        raise ValueError(f"SSH configuration '{ssh_name}' not found in config.json")
    ssh_config = config["ssh_config"][ssh_name]
    return [
        "ssh",
        "-i", ssh_config["identity_file"],
        "-p", str(ssh_config["port"]),
        f"{ssh_config['user']}@{ssh_config['hostname']}"
    ]

def check_tmux_session(session_id, ssh_name=None):
    try:
        if ssh_name:
            ssh_cmd = get_ssh_command(ssh_name)
            has_session_cmd = ssh_cmd + ['tmux', 'has-session', '-t', session_id]
            list_panes_cmd = ssh_cmd + ['tmux', 'list-panes', '-t', session_id, '-F', '#{pane_active}']
            result = subprocess.run(has_session_cmd, capture_output=True, text=True)
            if result.returncode != 0:
                return False
            
            result = subprocess.run(list_panes_cmd, capture_output=True, text=True)
            return len(result.stdout.strip()) > 0
        else:
            result = subprocess.run(['tmux', 'has-session', '-t', session_id], capture_output=True, text=True)
            if result.returncode != 0:
                return False
            result = subprocess.run(['tmux', 'list-panes', '-t', session_id, '-F', '#{pane_active}'], capture_output=True, text=True)
            return len(result.stdout.strip()) > 0
    except Exception as e:
        logging.error(f"Error checking tmux session: {e}")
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
        logging.info("Email sent successfully")
    except Exception as e:
        logging.error(f"Failed to send email: {e}")

def validate_session_id(session_id, ssh_name=None):
    if ssh_name:
        ssh_cmd = get_ssh_command(ssh_name)
        result = subprocess.run(ssh_cmd + ['tmux', 'has-session', '-t', session_id], 
                              capture_output=True, text=True)
        if result.returncode != 0:
            print(f"错误：远程服务器 {ssh_name} 上的tmux会话 {session_id} 不存在")
            sys.exit(1)
    else:
        result = subprocess.run(['tmux', 'has-session', '-t', session_id], capture_output=True, text=True)
        if result.returncode != 0:
            print(f"错误：tmux会话 {session_id} 不存在")
            sys.exit(1)
    return session_id

def main():
    parser = argparse.ArgumentParser(description='监控tmux会话并发送邮件通知')
    parser.add_argument('ssh_name', nargs='?', help='SSH配置名称（可选，用于远程监控）')
    parser.add_argument('session_id', help='要监控的tmux会话ID')
    args = parser.parse_args()

    session_id = validate_session_id(args.session_id, args.ssh_name)
    config = load_config()

    location = f"远程服务器 {args.ssh_name}" if args.ssh_name else "本地"
    logging.info(f"Starting tmux session monitor for session {session_id} on {location}")
    print(f"开始监控{location}上的tmux会话 {session_id}，按Ctrl+C停止监控")

    try:
        start_monitor_time = time.time()
        while True:
            if not check_tmux_session(session_id, args.ssh_name):
                logging.warning(f"Tmux session {session_id} on {location} is not running")
                if time.time() - start_monitor_time > NOTIFY_THRESHOLD:
                    subject = f"警告：{location}上的Tmux会话 {session_id} 已停止运行"
                    content = f"{location}上的Tmux会话 {session_id} 中的任务已经停止运行，请检查！"
                    send_email(config, subject, content)
                else:
                    logging.info(f"Tmux session {session_id} on {location} is not running")
                    break
            time.sleep(MONITOR_INTERVAL)
    except KeyboardInterrupt:
        print("\n停止监控")
        logging.info("Monitoring stopped by user")
        sys.exit(0)

if __name__ == "__main__":
    main()
