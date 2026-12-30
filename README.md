# 成都燃气 (Chengdu Gas) for Home Assistant

将成都燃气微网厅（<https://m.cdgas.com/page/index.html#/login>）的数据接入 Home Assistant 的自定义集成。

## 功能

- 支持 **账号密码登录** 和 **短信验证码登录** 两种配置方式
- 登录后自动使用成都燃气的加密协议（RSA + AES-128-ECB）请求云端接口
- 自动保存 token，token 失效时（密码登录模式）自动重新登录
- 每 30 分钟刷新一次数据

### 提供的实体

| 实体 | 说明 |
| --- | --- |
| `sensor.cdgas_account_balance` | 账户余额（CNY），属性中含表具列表和采暖标记 |
| `sensor.cdgas_arrears` | 欠费金额（CNY） |
| `sensor.cdgas_usable_days` | 预计可用天数（余额可用天数） |
| `sensor.cdgas_latest_gas_amount` | 最近一期用气量（m³） |
| `sensor.cdgas_latest_gas_fee` | 最近一期燃气费（CNY） |
| `sensor.cdgas_latest_meter_reading` | 最新抄表读数（m³） |
| `sensor.cdgas_user_name` | 用户姓名（脱敏） |
| `sensor.cdgas_user_address` | 用户地址（脱敏） |
| `sensor.cdgas_user_no` | 燃气户号 |
| `sensor.cdgas_bills` | 账单记录条数，属性 `records` 为最近 12 条账单 |
| `sensor.cdgas_meter_records` | 抄表记录条数，属性 `records` 为最近 12 条抄表记录 |
| `binary_sensor.cdgas_heating_user` | 是否为采暖用户 |

## 安装

1. 在 Home Assistant 的 Marketplace / HACS 中添加自定义仓库：
   `https://github.com/ldh181808536-droid/ha-cdgas`
2. 搜索并安装 **成都燃气 (Chengdu Gas)**，重启 Home Assistant。
3. 进入 **设置 → 设备与服务 → 添加集成**，搜索 **成都燃气**。
4. 选择登录方式：
   - **账号密码登录**：填写手机号 + 密码（推荐，token 过期可自动重登）
   - **短信验证码登录**：填写手机号后，到下一步输入收到的短信验证码
5. 提交后即可在设备与实体中看到生成的传感器。

> 凭据仅保存在 Home Assistant 本地的配置项中，请勿分享你的 HA 备份文件或日志。

## 说明

- 本集成使用的是成都燃气移动端公开前端调用的非官方接口，接口可能随时变更。
- 敏感信息（姓名、地址）为接口返回的脱敏字段；账单、抄表历史仅保存最近若干条在实体属性中。