import os
import re
import json
import time
import smtplib
import logging
import threading
import subprocess
from datetime import datetime, timedelta
from email.header import Header
from email.mime.text import MIMEText
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from flask import Flask, render_template, request, jsonify, session, redirect, url_for

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('app.log'),
        logging.StreamHandler()  # Also keep console output
    ]
)
logger = logging.getLogger(__name__)

app = Flask(__name__)
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///monitors.db'
app.config['SECRET_KEY'] = os.urandom(24)  # 用于session加密
db = SQLAlchemy(app)

MAX_RETRIES = 3
RETRY_DELAY = 10
MONITOR_INTERVAL = 60
MAX_LOG_LENGTH = 1000

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(128))
    is_admin = db.Column(db.Boolean, default=False)
    is_active = db.Column(db.Boolean, default=True)  # 添加用户状态字段
    ssh_configs = db.Column(db.Text)  # JSON string of SSH configurations
    created_at = db.Column(db.DateTime, default=datetime.now)
    monitors = db.relationship('Monitor', backref='user', lazy=True)
    def set_password(self, password):
        self.password_hash = generate_password_hash(password)
    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

class LogCache(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    monitor_id = db.Column(db.Integer, db.ForeignKey('monitor.id'), nullable=False)
    content = db.Column(db.Text)  # Store the last MAX_LOG_LENGTH lines
    last_updated = db.Column(db.DateTime, default=datetime.now)

    def update_content(self, new_content):
        """Update the cached content, keeping only the last MAX_LOG_LENGTH lines"""
        if new_content:
            lines = new_content.splitlines()
            if len(lines) > MAX_LOG_LENGTH:
                lines = lines[-MAX_LOG_LENGTH:]
            self.content = '\n'.join(lines)
        self.last_updated = datetime.now()

class Monitor(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    pid = db.Column(db.String(20), nullable=False)
    alias = db.Column(db.String(100))  # Add alias field
    note = db.Column(db.Text)  # Add note field
    ssh_name = db.Column(db.String(50))
    log_file_path = db.Column(db.String(500))  # Add log file path field
    is_active = db.Column(db.Boolean, default=True)
    last_check = db.Column(db.DateTime, default=datetime.now)
    created_at = db.Column(db.DateTime, default=datetime.now)
    start_time = db.Column(db.DateTime, default=datetime.now)
    end_time = db.Column(db.DateTime)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    log_cache = db.relationship('LogCache', backref='monitor', uselist=False, cascade='all, delete-orphan')
    # Add unique constraint for ssh_name and pid combination
    __table_args__ = (
        db.UniqueConstraint('ssh_name', 'pid', 'user_id', name='uix_monitor_ssh_pid_user'),
    )

def load_config():
    try:
        with open('config.json', 'r') as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"Failed to load config: {e}")
        raise

def get_ssh_command(ssh_name, user):
    if not user.ssh_configs:
        raise ValueError("No SSH configurations found for user")
    try:
        ssh_configs = json.loads(user.ssh_configs)
        if not isinstance(ssh_configs, dict):
            raise ValueError("Invalid SSH configuration format")
        if ssh_name not in ssh_configs:
            raise ValueError(f"SSH configuration '{ssh_name}' not found in user's config")
        ssh_config = ssh_configs[ssh_name]
        cmd = ["ssh", "-o", "StrictHostKeyChecking=no"]
        # Add proxy jump if configured
        if "proxy_jump" in ssh_config:
            proxy_config = ssh_configs[ssh_config["proxy_jump"]]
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
    except json.JSONDecodeError:
        raise ValueError("Invalid JSON format in SSH configuration")
    except Exception as e:
        raise ValueError(f"Error processing SSH configuration: {str(e)}")

def get_full_log_content(log_path, ssh_name=None, user=None):
    """Get the full content of a log file, but limit to last 1000 lines"""
    if not log_path:
        return None
    try:
        if ssh_name:
            cmd = get_ssh_command(ssh_name, user) + ["tail", "-n", str(MAX_LOG_LENGTH), log_path]
        else:
            cmd = ["tail", "-n", str(MAX_LOG_LENGTH), log_path]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode == 0:
            return result.stdout.strip()
        else:
            logger.error(f"Error reading log file {log_path}: {result.stderr}")
            return None
    except Exception as e:
        logger.error(f"Error reading log file {log_path}: {str(e)}")
        return None

def get_log_content(log_path, ssh_name=None, user=None):
    """Get the last MAX_LOG_LENGTH lines of a log file for quick preview"""
    if not log_path:
        return f"not log_path: {log_path}"
    try:
        if ssh_name:
            cmd = get_ssh_command(ssh_name, user) + ["tail", "-n", str(MAX_LOG_LENGTH), log_path]
        else:
            cmd = ["tail", "-n", str(MAX_LOG_LENGTH), log_path]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode == 0:
            log_context = result.stdout.strip()
            return log_context if log_context else "NULL"
        else:
            logger.error(f"Error reading log file {log_path}: {result.stderr}")
            return f"Error reading log file {log_path}: {result.stderr}"
    except Exception as e:
        logger.error(f"Error reading log file {log_path}: {str(e)}")
        return f"Error reading log file {log_path}: {str(e)}"

def update_log_cache(monitor):
    """Update the log cache for a monitor"""
    if not monitor.log_file_path or not monitor.is_active:
        return None
    
    try:
        log_content = get_full_log_content(monitor.log_file_path, monitor.ssh_name, monitor.user)
        if log_content is not None:
            if monitor.log_cache is None:
                monitor.log_cache = LogCache(monitor_id=monitor.id)
            monitor.log_cache.update_content(log_content)
            db.session.commit()
            return log_content
    except Exception as e:
        logger.error(f"Error updating log cache for monitor {monitor.id}: {str(e)}")
    return None

def check_pid_alive(pid, ssh_name=None, user=None, log_path=None):
    for attempt in range(MAX_RETRIES):
        try:
            if ssh_name:
                cmd = get_ssh_command(ssh_name, user) + ["ps", "-p", str(pid), ">/dev/null", "2>&1", "&&", "echo", "1", "||", "echo", "0"]
            else:
                cmd = ["ps", "-p", str(pid), ">/dev/null", "2>&1", "&&", "echo", "1", "||", "echo", "0"]
            result = subprocess.run(cmd, capture_output=True, text=True)
            is_alive = result.stdout.strip() == "1"
            logger.info(f"{cmd} PID {pid} is {'alive' if is_alive else 'not alive'} (attempt {attempt + 1}/{MAX_RETRIES})")
            
            # Get log content if path is provided
            log_content = get_log_content(log_path, ssh_name, user) if is_alive else None
            
            return is_alive, log_content
        except Exception as e:
            logger.error(f"Error checking pid {pid} (attempt {attempt + 1}/{MAX_RETRIES}): {str(e)}")
            if attempt < MAX_RETRIES - 1:  # If not the last attempt
                logger.info(f"Waiting {RETRY_DELAY} seconds before retry...")
                time.sleep(RETRY_DELAY)
            else:
                logger.error(f"All {MAX_RETRIES} attempts failed for pid {pid}")
                return None, None  # Return None to indicate all retries failed
    return None, None  # This line should never be reached, but added for safety

def send_email(config, subject, content, recipient):
    try:
        msg = MIMEText(content, 'plain', 'utf-8')
        msg['Subject'] = Header(subject, 'utf-8')
        msg['From'] = config['mail_config']['mail_sender']
        msg['To'] = recipient
        with smtplib.SMTP(config['mail_config']['mail_smtp_domain'], config['mail_config']['mail_smtp_port']) as server:
            server.starttls()
            server.login(config['mail_config']['mail_sender'], config['mail_config']['mail_passwd'])
            server.send_message(msg)
        logger.info(f"Email sent successfully to {recipient}")
    except Exception as e:
        logger.error(f"Failed to send email: {e}")

def monitor_thread():
    while True:
        with app.app_context():
            monitors = Monitor.query.filter_by(is_active=True).all()
            config = load_config()
            for monitor in monitors:
                is_alive, log_content = check_pid_alive(monitor.pid, monitor.ssh_name, monitor.user, monitor.log_file_path)
                monitor.last_check = datetime.now()
                if is_alive is None:  # All retries failed
                    location = f"远程服务器{monitor.ssh_name}" if monitor.ssh_name else "本地"
                    subject = f"警告：{location}上的进程{monitor.pid}连接异常"
                    content = f"{location}上的进程{monitor.pid}连续{MAX_RETRIES}次检查失败，可能是网络连接问题，请检查！"
                    send_email(config, subject, content, monitor.user.email)
                    monitor.is_active = False
                    monitor.end_time = datetime.now()
                    duration = monitor.end_time - monitor.start_time
                    hours = duration.total_seconds() / 3600
                    logger.info(f"进程 {monitor.pid} 连接异常，设置 is_active=False，运行时间：{hours:.2f}小时")
                elif not is_alive:  # Process is actually dead
                    location = f"远程服务器{monitor.ssh_name}" if monitor.ssh_name else "本地"
                    monitor.end_time = datetime.now()
                    duration = monitor.end_time - monitor.start_time
                    hours = duration.total_seconds() / 3600
                    subject = f"警告：{location}上的进程{monitor.pid}已停止运行"
                    content = f"{location}上的进程{monitor.pid}已经停止运行\n" \
                             f"开始时间：{monitor.start_time.strftime('%Y-%m-%d %H:%M:%S')}\n" \
                             f"结束时间：{monitor.end_time.strftime('%Y-%m-%d %H:%M:%S')}\n" \
                             f"持续运行时间：{hours:.2f}小时"
                    send_email(config, subject, content, monitor.user.email)
                    monitor.is_active = False
                    logger.info(f"进程 {monitor.pid} 已停止，设置 is_active=False")
                else:  # Process is alive, update log cache
                    update_log_cache(monitor)
                db.session.commit()
        time.sleep(MONITOR_INTERVAL)  # Check every minute

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form.get('email')
        password = request.form.get('password')
        user = User.query.filter_by(email=email).first()
        if user and user.check_password(password):
            if not user.is_active:
                return render_template('login.html', error='账户已被禁用')
            session['user_id'] = user.id
            return redirect(url_for('index'))
        return render_template('login.html', error='邮箱或密码错误')
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.pop('user_id', None)
    return redirect(url_for('login'))

@app.route('/')
def index():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    user = db.session.get(User, session['user_id'])
    if not user:
        session.pop('user_id', None)
        return redirect(url_for('login'))
    monitors = Monitor.query.filter_by(user_id=user.id).order_by(Monitor.created_at.desc()).all()
    ssh_names = []
    if user.ssh_configs:
        try:
            # 添加调试日志
            logger.debug(f"User SSH configs: {user.ssh_configs}")
            ssh_configs = json.loads(user.ssh_configs)
            logger.debug(f"Parsed SSH configs: {ssh_configs}")
            if isinstance(ssh_configs, dict):
                for key, value in ssh_configs.items():
                    if "hidden" not in value or not value['hidden']:
                        ssh_names.append(key)
                logger.debug(f"SSH names: {ssh_names}")
        except (json.JSONDecodeError, AttributeError) as e:
            logger.error(f"Error parsing SSH configs: {str(e)}")
            pass
    return render_template('index.html', monitors=monitors, ssh_names=ssh_names, user=user)

# 添加模板上下文处理器
@app.context_processor
def utility_processor():
    def get_user(user_id):
        return db.session.get(User, user_id)
    def now():
        return datetime.now()
    return dict(get_user=get_user, now=now)

@app.route('/add_monitor', methods=['POST'])
def add_monitor():
    if 'user_id' not in session:
        return jsonify({'error': '请先登录'}), 401
    user = db.session.get(User, session['user_id'])
    if not user:
        return jsonify({'error': '用户不存在'}), 401
    data = request.json
    pid = data.get('pid')
    ssh_name = data.get('ssh_name')
    alias = data.get('alias')  # Get alias from request
    log_file_path = data.get('log_file_path')  # Get log file path from request
    if not pid:
        return jsonify({'error': 'PID is required'}), 400
    try:
        # Validate PID
        int(pid)
    except ValueError:
        return jsonify({'error': 'Invalid PID format'}), 400
    try:
        # Check if already monitoring this PID
        existing = Monitor.query.filter_by(
            pid=pid,
            ssh_name=ssh_name,
            user_id=user.id
        ).first()
        if existing:
            if existing.is_active:
                return jsonify({'error': '该进程已经在监控中'}), 400
            else:
                # If monitor exists but is inactive, reactivate it
                existing.is_active = True
                existing.start_time = datetime.now()
                existing.end_time = None
                existing.alias = alias or existing.alias
                existing.log_file_path = log_file_path  # Update log file path
                db.session.commit()
                return jsonify({'message': '监控已重新激活'})
        # Check if process exists and get initial log content if path provided
        is_alive, log_content = check_pid_alive(pid, ssh_name, user, log_file_path)
        if not is_alive:
            location = f"远程服务器 {ssh_name}" if ssh_name else "本地"
            return jsonify({'error': f'在{location}上未找到进程 {pid}'}), 400
        # Generate default alias if not provided
        if not alias:
            alias = f"{ssh_name or 'local'}_{pid}"
        monitor = Monitor(
            pid=pid,
            ssh_name=ssh_name,
            alias=alias,
            log_file_path=log_file_path,  # Add log file path
            start_time=datetime.now(),
            user_id=user.id
        )
        db.session.add(monitor)
        db.session.commit()
        return jsonify({'message': '监控添加成功'})
    except Exception as e:
        logger.error(f"Error adding monitor: {str(e)}")
        return jsonify({'error': f'添加监控失败: {str(e)}'}), 500

@app.route('/remove_monitor/<int:monitor_id>', methods=['POST'])
def remove_monitor(monitor_id):
    if 'user_id' not in session:
        return jsonify({'error': '请先登录'}), 401
    monitor = db.session.get(Monitor, monitor_id)
    if not monitor:
        return jsonify({'error': '监控不存在'}), 404
    if monitor.user_id != session['user_id']:
        return jsonify({'error': '无权操作此监控'}), 403
    monitor.is_active = False
    monitor.last_check = datetime.now()
    monitor.end_time = datetime.now()  # 记录手动停止时间
    db.session.commit()
    logger.info(f"手动停止监控进程 {monitor.pid}，设置 is_active=False")
    return jsonify({'message': '监控已停止'})

@app.route('/delete_monitor/<int:monitor_id>', methods=['POST'])
def delete_monitor(monitor_id):
    if 'user_id' not in session:
        return jsonify({'error': '请先登录'}), 401
    monitor = db.session.get(Monitor, monitor_id)
    if not monitor:
        return jsonify({'error': '监控不存在'}), 404
    if monitor.user_id != session['user_id']:
        return jsonify({'error': '无权操作此监控'}), 403
    # Check if monitor has been manually stopped
    if monitor.is_active:
        return jsonify({'error': '请先停止监控后再删除记录'}), 400
    # Delete the monitor record
    db.session.delete(monitor)
    db.session.commit()
    return jsonify({'message': '监控记录已删除'})

@app.route('/restart_monitor/<int:monitor_id>', methods=['POST'])
def restart_monitor(monitor_id):
    if 'user_id' not in session:
        return jsonify({'error': '请先登录'}), 401
    monitor = db.session.get(Monitor, monitor_id)
    if not monitor:
        return jsonify({'error': '监控不存在'}), 404
    if monitor.user_id != session['user_id']:
        return jsonify({'error': '无权操作此监控'}), 403
    if monitor.is_active:
        return jsonify({'error': '监控已在运行中'}), 400
    # 检查进程是否还在
    user = db.session.get(User, session['user_id'])
    if not check_pid_alive(monitor.pid, monitor.ssh_name, user):
        location = f"远程服务器 {monitor.ssh_name}" if monitor.ssh_name else "本地"
        return jsonify({'error': f'在{location}上未找到进程 {monitor.pid}，无法重启监控'}), 400
    monitor.is_active = True
    monitor.start_time = datetime.now()
    monitor.end_time = None
    db.session.commit()
    return jsonify({'message': '监控已重新启动'})

# 管理员路由
@app.route('/admin/users', methods=['GET'])
def admin_users():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    user = db.session.get(User, session['user_id'])
    if not user or not user.is_admin:
        return jsonify({'error': '无权访问'}), 403
    users = User.query.all()
    return render_template('admin/users.html', users=users)

@app.route('/admin/users/<int:user_id>/ssh_configs', methods=['GET'])
def get_user_ssh_configs(user_id):
    if 'user_id' not in session:
        return jsonify({'error': '请先登录'}), 401
    admin = db.session.get(User, session['user_id'])
    if not admin or not admin.is_admin:
        return jsonify({'error': '无权操作'}), 403
    user = db.session.get(User, user_id)
    if not user:
        return jsonify({'error': '用户不存在'}), 404
    return jsonify({'ssh_configs': user.ssh_configs or '{}'})

@app.route('/admin/add_user', methods=['POST'])
def admin_add_user():
    if 'user_id' not in session:
        return jsonify({'error': '请先登录'}), 401
    admin = db.session.get(User, session['user_id'])
    if not admin or not admin.is_admin:
        return jsonify({'error': '无权操作'}), 403
    data = request.json
    email = data.get('email')
    password = data.get('password')
    ssh_configs = data.get('ssh_configs', '{}')
    if not email or not password:
        return jsonify({'error': '邮箱和密码不能为空'}), 400
    # 检查邮箱是否已存在
    if User.query.filter_by(email=email).first():
        return jsonify({'error': '该邮箱已被注册'}), 400
    try:
        # 验证SSH配置是否为有效的JSON
        ssh_configs_dict = json.loads(ssh_configs)
        if not isinstance(ssh_configs_dict, dict):
            return jsonify({'error': 'SSH配置必须是有效的JSON对象'}), 400
        # 验证每个SSH配置的格式
        for name, config in ssh_configs_dict.items():
            required_fields = ['hostname', 'user', 'port', 'identity_file']
            for field in required_fields:
                if field not in config:
                    return jsonify({'error': f'SSH配置 {name} 缺少必要字段: {field}'}), 400
            if not isinstance(config['port'], int):
                return jsonify({'error': f'SSH配置 {name} 的端口必须是数字'}), 400
        # 创建新用户
        user = User(
            email=email,
            ssh_configs=json.dumps(ssh_configs_dict),
            is_active=True  # 默认启用新用户
        )
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        return jsonify({'message': '用户添加成功'})
    except json.JSONDecodeError:
        return jsonify({'error': 'SSH配置必须是有效的JSON格式'}), 400
    except Exception as e:
        db.session.rollback()  # 发生错误时回滚
        return jsonify({'error': f'添加用户失败: {str(e)}'}), 500

@app.route('/admin/update_ssh_configs', methods=['POST'])
def admin_update_ssh_configs():
    if 'user_id' not in session:
        return jsonify({'error': '请先登录'}), 401
    admin = db.session.get(User, session['user_id'])
    if not admin or not admin.is_admin:
        return jsonify({'error': '无权操作'}), 403
    data = request.json
    user_id = data.get('user_id')
    ssh_configs = data.get('ssh_configs')
    if not user_id or not ssh_configs:
        return jsonify({'error': '参数不完整'}), 400
    user = db.session.get(User, user_id)
    if not user:
        return jsonify({'error': '用户不存在'}), 404
    try:
        # 验证SSH配置是否为有效的JSON
        ssh_configs_dict = json.loads(ssh_configs)
        if not isinstance(ssh_configs_dict, dict):
            return jsonify({'error': 'SSH配置必须是有效的JSON对象'}), 400
        # 验证每个SSH配置的格式
        for name, config in ssh_configs_dict.items():
            required_fields = ['hostname', 'user', 'port', 'identity_file']
            for field in required_fields:
                if field not in config:
                    return jsonify({'error': f'SSH配置 {name} 缺少必要字段: {field}'}), 400
            if not isinstance(config['port'], int):
                return jsonify({'error': f'SSH配置 {name} 的端口必须是数字'}), 400
        # 将配置转换为JSON字符串并存储
        user.ssh_configs = json.dumps(ssh_configs_dict)
        db.session.commit()
        return jsonify({'message': 'SSH配置更新成功'})
    except json.JSONDecodeError:
        return jsonify({'error': 'SSH配置必须是有效的JSON格式'}), 400
    except Exception as e:
        return jsonify({'error': f'更新SSH配置失败: {str(e)}'}), 500

@app.route('/admin/update_user_status', methods=['POST'])
def admin_update_user_status():
    if 'user_id' not in session:
        return jsonify({'error': '请先登录'}), 401
    admin = db.session.get(User, session['user_id'])
    if not admin or not admin.is_admin:
        return jsonify({'error': '无权操作'}), 403
    data = request.json
    user_id = data.get('user_id')
    is_active = data.get('is_active')
    if user_id is None or is_active is None:
        return jsonify({'error': '参数不完整'}), 40
    user = db.session.get(User, user_id)
    if not user:
        return jsonify({'error': '用户不存在'}), 404
    # 不允许修改自己的状态
    if user.id == admin.id:
        return jsonify({'error': '不能修改自己的状态'}), 400
    try:
        user.is_active = is_active
        db.session.commit()
        return jsonify({'message': '用户状态更新成功'})
    except Exception as e:
        return jsonify({'error': f'更新用户状态失败: {str(e)}'}), 500

@app.route('/admin/update_user_admin', methods=['POST'])
def admin_update_user_admin():
    if 'user_id' not in session:
        return jsonify({'error': '请先登录'}), 401
    admin = db.session.get(User, session['user_id'])
    if not admin or not admin.is_admin:
        return jsonify({'error': '无权操作'}), 403
    data = request.json
    user_id = data.get('user_id')
    is_admin = data.get('is_admin')
    if user_id is None or is_admin is None:
        return jsonify({'error': '参数不完整'}), 400
    user = db.session.get(User, user_id)
    if not user:
        return jsonify({'error': '用户不存在'}), 404
    # 不允许修改自己的管理员权限
    if user.id == admin.id:
        return jsonify({'error': '不能修改自己的管理员权限'}), 400
    try:
        user.is_admin = is_admin
        db.session.commit()
        return jsonify({'message': '用户权限更新成功'})
    except Exception as e:
        return jsonify({'error': f'更新用户权限失败: {str(e)}'}), 500

@app.route('/admin/update_user_password', methods=['POST'])
def admin_update_user_password():
    if 'user_id' not in session:
        return jsonify({'error': '请先登录'}), 401
    admin = db.session.get(User, session['user_id'])
    if not admin or not admin.is_admin:
        return jsonify({'error': '无权操作'}), 403
    data = request.json
    user_id = data.get('user_id')
    new_password = data.get('new_password')
    if not user_id or not new_password:
        return jsonify({'error': '参数不完整'}), 400
    user = db.session.get(User, user_id)
    if not user:
        return jsonify({'error': '用户不存在'}), 404
    try:
        user.set_password(new_password)
        db.session.commit()
        return jsonify({'message': '密码更新成功'})
    except Exception as e:
        return jsonify({'error': f'更新密码失败: {str(e)}'}), 500

@app.route('/refresh_all_monitors', methods=['POST'])
def refresh_all_monitors():
    if 'user_id' not in session:
        return '', 401
    user = db.session.get(User, session['user_id'])
    if not user:
        return '', 401
    monitors = Monitor.query.filter_by(user_id=user.id).all()
    for monitor in monitors:
        if monitor.is_active:
            alive, log_content = check_pid_alive(monitor.pid, monitor.ssh_name, user, monitor.log_file_path)
            monitor.last_check = datetime.now()
            if alive is None:
                monitor.is_active = False
                monitor.end_time = datetime.now()
            elif not alive:
                monitor.is_active = False
                monitor.end_time = datetime.now()
    db.session.commit()
    return '', 200

@app.route('/update_monitor_note/<int:monitor_id>', methods=['POST'])
def update_monitor_note(monitor_id):
    if 'user_id' not in session:
        return jsonify({'error': '请先登录'}), 401
    monitor = db.session.get(Monitor, monitor_id)
    if not monitor:
        return jsonify({'error': '监控不存在'}), 404
    if monitor.user_id != session['user_id']:
        return jsonify({'error': '无权操作此监控'}), 403
    
    data = request.json
    note = data.get('note')
    
    try:
        monitor.note = note
        db.session.commit()
        return jsonify({'message': '备注更新成功'})
    except Exception as e:
        logger.error(f"更新备注失败: {str(e)}")
        return jsonify({'error': f'更新备注失败: {str(e)}'}), 500

@app.route('/get_log_content/<int:monitor_id>', methods=['GET'])
def get_monitor_log_content(monitor_id):
    if 'user_id' not in session:
        return jsonify({'error': '请先登录'}), 401
    monitor = db.session.get(Monitor, monitor_id)
    if not monitor:
        return jsonify({'error': '监控不存在'}), 404
    if monitor.user_id != session['user_id']:
        return jsonify({'error': '无权操作此监控'}), 403
    
    if not monitor.log_file_path:
        return jsonify({'log_content': None})
    
    try:
        # 如果进程活跃，尝试获取最新日志
        if monitor.is_active:
            # First try to get content from cache
            if monitor.log_cache and monitor.log_cache.last_updated > datetime.now() - timedelta(seconds=30):
                return jsonify({'log_content': monitor.log_cache.content})
            
            # If cache is old or doesn't exist, update it
            log_content = update_log_cache(monitor)
            if log_content is not None:
                return jsonify({'log_content': log_content})
            
            # If updating cache failed, try to get just the last MAX_LOG_LENGTH lines
            _, log_content = check_pid_alive(monitor.pid, monitor.ssh_name, monitor.user, monitor.log_file_path)
            return jsonify({'log_content': log_content})
        else:
            # 如果进程已停止，返回最后一次缓存的内容
            if monitor.log_cache:
                return jsonify({
                    'log_content': monitor.log_cache.content,
                    'status': 'inactive',
                    'last_updated': monitor.log_cache.last_updated.strftime('%Y-%m-%d %H:%M:%S')
                })
            return jsonify({'log_content': '进程已停止，且没有日志缓存'})
    except Exception as e:
        logger.error(f"Error getting log content: {str(e)}")
        return jsonify({'error': f'获取日志内容失败: {str(e)}'}), 500

if __name__ == '__main__':
    config = load_config()
    MAX_RETRIES = config['system']['max_retries']
    RETRY_DELAY = config['system']['retry_delay']
    MONITOR_INTERVAL = config['system']['monitor_interval']
    MAX_LOG_LENGTH = config['system']['max_log_length']
    with app.app_context():
        try:
            # 尝试创建所有表
            db.create_all()
            logger.info("数据库表创建成功")
            # 创建默认管理员账户
            admin = User.query.filter_by(email='admin@example.com').first()
            if not admin:
                admin = User(email='admin@example.com', is_admin=True)
                admin.set_password('admin123')  # 请修改为安全的密码
                db.session.add(admin)
                db.session.commit()
                logger.info("默认管理员账户创建成功")
        except Exception as e:
            logger.error(f"数据库初始化错误: {e}")
            # 如果出错，删除数据库文件并重新创建
            db_path = 'instance/monitors.db'
            if os.path.exists(db_path):
                os.remove(db_path)
                logger.info("已删除旧的数据库文件")
            db.create_all()
            logger.info("已重新创建数据库表")
    # Start monitoring thread
    thread = threading.Thread(target=monitor_thread, daemon=True)
    thread.start()
    # 禁用调试模式，避免请求被处理两次
    app.run(host='0.0.0.0', port=5000)
