apt 证据说明

01-lock-competition-full.log：受控 apt 锁竞争，命令与工作流完全相同，退出码 100；锁由外部并发 apt-get 持有。
02-external-google-source-full.log：释放锁后完全相同的命令仍失败，首个有效异常为不可达的 dl.google.com Chrome 源，退出码 100；这是本机外部源/网络问题。
03-disabled-google-source-success-full.log：仅临时移走 /etc/apt/sources.list.d/google-chrome.sources 后运行完全相同命令，退出码 0；命令本身与工作流未改动。命令完成后已恢复源文件，仓库未提交系统文件。
