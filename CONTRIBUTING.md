# 参与贡献

## 提交前

```powershell
python selftest.py -v      # 必须全绿（CI 也会跑这一条）
```

改动如果涉及界面，顺手确认三档窗口都不超宽：

```powershell
python -m n3tui --snapshot $env:TEMP\f --size 120x30
python -m n3tui --snapshot $env:TEMP\f --size 80x24
```

## 约定

- **`vendor/n3-b-mini/` 保持原样**：它是上游的 vendored 副本（含自己的 LICENSE/NOTICE），
  升级时整目录替换，不要在里面改代码。要改行为请在 `n3tui/` 里包一层。
- **`vendor/n3-b-mini/third_party/e420z/src/` 不要删**：那是随包分发的设备端 `.so` 的
  对应源码，AGPL-3.0 要求它必须在仓库里。
- **纯标准库**：TUI 不引入第三方依赖（目标机器零安装）。加依赖前先想清楚。
- **`run.bat` 只能是 ASCII**：cmd 按 OEM 代码页读 `.bat`，中文会让它瞬间退出。
- **不要静默截断**：界面放不下时要滚动或省略并提示，不能悄悄吃内容（`selftest` 有断言）。
- 中文文案集中在 `n3tui/content.py`；界面代码里不要散落长句。

## 许可

提交即表示你同意以 **AGPL-3.0**（见 `LICENSE`）分发你的贡献，并保留 `NOTICE` 里
E420Z / N3 ROOT 的署名与链接。
