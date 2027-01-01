# kkMemorizeVocabulary

[English](README.md) | **简体中文**

一个适用于 Windows 10/11 x64 的离线单词本，并试验性支持在 Apple Silicon macOS 上源码运行及未签名应用。界面为中文，可整理自己的单词和释义、遮住答案复习，以及按十七天复习计划背单词。所有数据保存在本机。

## 安装

1. 打开 [Releases 发布页](https://github.com/whyCanNotKK/kkMemorizeVocabulary/releases/latest)。
2. 在 **Assets（附件）** 中下载 **kkMemorizeVocabulary-Setup.exe**。
3. 双击安装程序，按提示完成安装，再从开始菜单或桌面快捷方式打开软件。

安装包已包含运行环境，无需另装 Python。

## macOS（Apple Silicon）

首轮支持 M1 及更新芯片，提供源码运行及 `.app` 打包，不提供签名和公证。克隆仓库后可双击 `start-macos.command` 启动源码版；首次运行会建立虚拟环境并安装依赖。请在 Apple Silicon Mac 上按[开发指南](docs/开发指南.md)构建。macOS 默认将数据和日志保存在 `~/Library/Application Support/kkMemorizeVocabulary`。

## 准备自己的单词

**软件不内置词库或词典，需要自己输入或导入单词和释义。**

- **手动输入**：在录入区填写单词、词性和释义后保存；可选填音标，支持多条释义和关联词。
- **导入词表**：点击导入按钮，选择本软件支持的 JSON 单词文件；也可以将已有词条导出，供后续使用或备份。

单词放入“待记”后，打开“十七天背单词”即可开始学习。

点击扬声器朗读对应的词，或按 **Alt+J** 朗读主词。按住 **Alt**，配合 **Q W E R T Y U I O P** 依次朗读前十个关联词。Mac 上使用 **Option（⌥）** 代替 Alt。朗读使用本机已安装的离线英语语音，优先美式英语。十七天背单词页默认在聚焦到单词时朗读主词，可在设置中改为揭示释义时朗读，或关闭自动朗读。

源码运行、测试和打包方法见[开发指南](docs/开发指南.md)。
