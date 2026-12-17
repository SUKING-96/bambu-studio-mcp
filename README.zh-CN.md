# Bambu Studio MCP · 拓竹切片工程助手

[English](README.md) · [只读示例](examples/wall-loops-lab/README.zh-CN.md) · [配套 FDM 打印工艺 Skill](https://github.com/SUKING-96/fdm-printing-skill)

让 AI 助手读取保存在电脑里的 3MF 工程，找出参数来源、比较两个版本的差异，再核对已经导出的刀路。这个社区项目通过本地 stdio 工作，面向 Windows 用户。

## 全局墙层数改到 4，为什么另一个零件还显示 3？

| 同一块板上的两个零件 | 改动前 | 改动后 | 原因 |
| --- | ---: | ---: | --- |
| 零件 A | 2 | **4** | 跟随全局参数 |
| 零件 B | 3 | **3** | 对象级单独指定了 3 |

[打开这组示例](examples/wall-loops-lab/README.zh-CN.md)。模型由脚本生成，复现上表不需要启动切片软件或连接打印机。

## 安装与第一次检查

在 Windows 上使用 Python 3.13。下载仓库并解压，在项目根目录打开 PowerShell。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe examples\wall-loops-lab\check_demo.py
```

脚本会启动独立的只读 MCP 进程，检查工程差异和两个对象的设置来源，退出时核对原文件内容未变。在 Codex 对应配置中可使用下面的示例，安装路径按实际位置填写。

```toml
[mcp_servers.bambu]
command = 'C:\work\bambu-studio-mcp\.venv\Scripts\bambu-studio-mcp.exe'
args = ["--mode", "read-only"]
```

其他客户端可参照[英文版 JSON 配置](README.md#quick-start)。新开会话后先请助手执行 `bambu_status` 核对模式。若需原生功能，安装位置与默认路径不同，可通过 `--exe` 指定实际的 Bambu Studio 可执行文件。

## 给助手的第一条任务

> 只读检查示例目录中的 before.3mf 和 after.3mf，分别列出全局、对象和零件设置的来源。说明预设名称是否与保存的层高一致，模型几何有没有变化，哪些结论必须查看切片才能确定。

已有工程请提供绝对路径。先查清打印板和对象编号，再比较设置，最后才判断刀路。未保存的界面值、机器料槽映射、实物强度都需要各自的证据。

## 三种模式

- `read-only` 为默认模式，可读工程、资料和受支持的窗口信息，不提供界面输入、工程写入或通过工具启动 Studio。
- `workspace` 增加本地输出与支持的原生任务。请选用工程副本与独立输出目录。
- `interactive` 还允许界面输入。点击、回车等可能触发真实设备动作，只在人工监督下使用。

本地运行时，MCP 工具仍可能将文件路径、工程内容和请求的截图交给 AI 客户端。请先核对客户端的数据处理方式。反馈时只提交能复现问题的匿名示例，避免上传原始模型、设备连接信息和完整日志。

## 版本与许可

当前为候选版。历史参数索引基于 `02.08.04.57`，原生切片限定 `02.09.02.65`。按版本查询条件，不把缺少资料的项目当成已验证。软件文件检查和切片预览都不能替代实机试打。

[许可 AGPL-3.0-only](LICENSE) · [资料来源](NOTICE.md) · [反馈问题](https://github.com/SUKING-96/bambu-studio-mcp/issues)。本项目独立开发，非拓竹官方产品。

[Codex 配置示例](codex-config.example.toml)
