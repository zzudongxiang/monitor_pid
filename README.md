# Monitor Tmux

有些任务需要放在tmux中后台运行，但是程序什么时候停止并不确定，所以需要配置邮件通知，当程序停止时可以及时得到通知

## 功能特点

- 监控 tmux 会话中的程序运行状态
- 当程序停止时自动发送邮件通知
- 支持自定义邮件通知内容
- 支持多个 tmux 会话同时监控

## 安装

1. 克隆仓库：
```bash
git clone https://gitee.com/zzudongxiang/monitor_tmux.git
cd mail_notify
```

2. 安装依赖：
```bash
pip install -r requirements.txt
```

## 配置

1. 复制配置文件模板：
```bash
cp config.example.json config.json
```

2. 编辑 `config.json` 文件，配置以下内容：
- 邮件服务器设置（SMTP）
- 发件人邮箱
- 收件人邮箱
- 监控的 tmux 远程 ssh 地址信息

## 使用方法

1. 在 tmux 中运行需要监控的程序：
```bash
tmux new -s my_session
```

2. 获取pid
- 可以通过脚本中添加`echo $$`直接打印当前的pid
- 可以通过`ps aux | grep <command>`查询对应的bashpid

3. 启动监控：
```bash
python monitor_pid.py <pid>
# or
python monitor_pid.py <ssh_server> <pid>
```

## 注意事项

- 确保已正确配置邮件服务器信息
- 确保 tmux 会话名称与配置文件中的名称匹配
- 建议在后台运行监控程序

## 许可证

MIT License
