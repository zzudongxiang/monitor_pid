# 进程监控系统

这是一个基于Web的进程监控系统，可以监控本地或远程服务器上的进程状态，并在进程停止时发送邮件通知。

## 功能特点

- 通过Web界面添加和管理进程监控
- 支持监控本地和远程服务器上的进程
- 实时显示进程状态
- 进程停止时自动发送邮件通知
- 支持多个进程同时监控
- 美观的响应式用户界面

## 系统要求

- Python 3.6+
- 现代浏览器（Chrome、Firefox、Safari等）

## 安装步骤

1. 克隆仓库：
```bash
git clone https://gitee.com/zzudongxiang/monitor_pid.git
cd mail_notify
```

2. 安装依赖：
```bash
pip install -r requirements.txt
```

3. 配置：
   - 复制 `config.example.json` 为 `config.json`
   - 在 `config.json` 中配置邮件和SSH设置

## 使用方法

1. 启动应用：
```bash
python app.py
```

2. 访问Web界面：
   - 打开浏览器访问 `http://localhost:5000`
   - 在表单中输入要监控的进程PID
   - 如果是远程进程，输入对应的SSH配置名称
   - 点击"添加监控"按钮

3. 管理监控：
   - 在监控列表中查看所有监控的进程
   - 可以随时停止对某个进程的监控
   - 进程状态会自动更新
   - 当进程停止时，系统会自动发送邮件通知

## 配置说明

在 `config.json` 中配置以下内容：

```json
{
    "system": {
        "monitor_interval": 60
    },
    "mail_config": {
        "mail_sender": "your-email@example.com",
        "mail_passwd": "your-password",
        "mail_smtp_domain": "smtp.example.com",
        "mail_smtp_port": 587,
        "mail_recver": ["recipient@example.com"]
    },
    "ssh_config": {
        "server_name": {
            "hostname": "server.example.com",
            "port": 22,
            "user": "username",
            "identity_file": "/path/to/private/key"
        }
    }
}
```

## 注意事项

- 确保配置的邮件服务器支持SMTP
- SSH密钥文件需要有正确的权限（600）
- 建议在生产环境中使用HTTPS
- 定期检查日志文件以排查问题

## 许可证

MIT License


The system will create a default admin account:

Email: admin@example.com

Password: admin123
