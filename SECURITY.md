# 安全

| 能力 | 风险 |
|---|---|
| blackbox RCE → root shell（4444，**无认证**） | 同网段任何人都能拿到 root，直到重启 |
| 往 `/vendor` 装 mod | 可能触发完整性校验、影响升级、极端情况砖机 |
| 码流转发到本机 | 只绑 `127.0.0.1`，别改成 `0.0.0.0` |

**建议**：只在自己设备上用；用完重启眼镜；眼镜接在只有你的网段；RNDIS 网卡别桥接到办公网。

## 法律（不是法律意见）

含绕过设备保护机制的链路，可能受反规避条款（DMCA §1201、EU 2009/24/EC §6）与厂商 ToS
约束。边界：只针对**你自己拥有**的眼镜，不访问他人设备、不暴露公网、不附带 DJI 固件或密钥。

## 报告

- **安全问题（漏洞 / 误用风险）**：请走本仓库的 **Security → Report a vulnerability**
  （GitHub Private vulnerability reporting），不要开公开 issue。48 小时内会有人看。
  没有可用通道时，开一个不含细节的 issue 说"有安全问题，需要私下渠道"即可。
- 本项目 bug：提 issue，附 `logs\crash-*.log`（先删掉路径里的用户名）。
- 上游漏洞：报给 `n3-b-mini` / E420Z，见 `NOTICE` 链接。
- 别贴设备序列号、完整 IP、抓包里的密钥。

更完整的对照见 [docs/COMPLIANCE.md](docs/COMPLIANCE.md)。
