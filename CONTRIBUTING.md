# 贡献

```powershell
python selftest.py -v      # 必须全绿
```

## 约定

- `vendor/n3-b-mini/` **保持原样**（上游 vendored，升级整目录替换）；改行为在 `n3tui/` 里包一层。
- `vendor/n3-b-mini/third_party/e420z/src/` **不能删**（AGPL 要求随二进制提供源码）。
- **纯标准库**：TUI 不引第三方依赖。
- `run.bat` **只能 ASCII**（cmd 按 OEM 代码页读 .bat）。
- 界面放不下要滚动并提示，**不许静默截断**（`selftest` 有断言）。
- 中文文案集中在 `n3tui/content.py`，界面代码里不散落长句。

提交即同意以 **AGPL-3.0** 分发，并保留 `NOTICE` 里 E420Z / N3 ROOT 的署名与链接。
