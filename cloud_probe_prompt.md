# 云端沙箱探测任务（复制这段到 WorkBuddy「云端」定时任务的提示词里）

在云端沙箱里执行以下命令并把完整输出原样回复给我，不要总结、不要改写：

```
python3 -c "import sys,platform;print('PY',sys.version);print('PLAT',platform.platform())"
python3 -c "import requests;print('requests OK',requests.__version__)" || echo "requests MISSING"
python3 -c "import yaml;print('yaml OK')" || echo "yaml MISSING"
curl -s -o /dev/null -w 'bili:%{http_code}\n' --max-time 15 https://api.bilibili.com/x/web-interface/nav
curl -s -o /dev/null -w 'sensenova:%{http_code}\n' --max-time 15 https://token.sensenova.cn/v1/models
python3 -c "import os;print('CWD',os.getcwd());print('HOME',os.path.expanduser('~'));import subprocess;print(subprocess.run(['ls','-la'],capture_output=True,text=True).stdout[:800])"
```

另外回答三个问题：
1. 输出里 requests / yaml 是否缺失？如果缺失，执行 `pip install requests pyyaml` 看能不能装上，把结果也贴出来。
2. 两个 curl 的 HTTP 状态码分别是多少？
3. `ls -la` 打出来的目录里有什么？有没有一个可以长期存放文件的工作目录？
