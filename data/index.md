# data/

预留目录。**现在不存东西。**

聊天记录的真源永远是微信自己的目录（`D:/xwechat_files/<wxid>/db_storage`），
本工具只读，不复制进来；解析前的解密副本放系统临时目录
（`%TEMP%/wechat_ctrl/decrypted/<wxid>`）。

以后确实需要长期保存的数据（比如你要留档的导出结果、统计中间表）再放这里。
目前唯一的写入场景是**你显式导出**时生成的 `exports/`：

```bash
python code/cli.py parse --chat 张三 --format xlsx     # → data/exports/张三_xxx.xlsx
```
