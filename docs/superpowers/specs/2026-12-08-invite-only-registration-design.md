# 邀请制注册（设计）

日期：2026-12-08  
状态：已评审待实现  

## 目标

1. 关闭开放注册：无有效邀请码不能注册。
2. 任意已登录活跃用户可生成**一次性**邀请码。
3. 配额：每位用户每个**上海时区自然月**最多生成 **5** 个码。
4. 用户可在登录后管理自己的码；管理员可查看全部邀请记录。

## 非目标

- 邀请邮件自动填码、邮件/短信发送。
- 多用途码、按角色不同配额。
- 邀请奖励或积分。

## 决策摘要

| 项 | 选择 |
|----|------|
| 注册 | 必填 `invite_code`；无效/已用/已撤销 → 403 |
| 码类型 | 一次性；注册成功事务内核销 |
| 谁可生成 | 任意 `is_active` 登录用户（含 admin） |
| 配额 | 上海自然月内 `created_at` 计数 ≤ 5（含已用与已撤销的生成次数） |
| 作废 | 生成者可 revoke 未使用的码；已使用不可撤销 |
| 管理员 | `GET /admin/invites` 全量列表 |

## 数据模型 `invite_codes`

| 列 | 类型 | 说明 |
|----|------|------|
| id | UUID PK | |
| code | String(32) unique indexed | 大写字母数字，约 10–12 位 |
| created_by | UUID FK users | 生成者 |
| created_at | timestamptz | 用于月度配额 |
| used_by | UUID FK users nullable | 使用者 |
| used_at | timestamptz nullable | |
| revoked_at | timestamptz nullable | |
| note | String(128) nullable | 可选备注 |

有效码条件：`revoked_at IS NULL AND used_at IS NULL`。

## API

- `POST /auth/register` body: `{ username, password, invite_code }`
- `POST /invites` body optional `{ note? }` → 生成（校验月配额）
- `GET /invites` → 当前用户的码列表
- `POST /invites/{id}/revoke` → 仅生成者，且未使用
- `GET /admin/invites?limit&offset` → 管理员全量

## UI

- 登录页注册：邀请码必填。
- 用户端「邀请好友」：生成、复制、列表、作废、本月剩余额度。
- 管理端：邀请记录列表。

## 成功标准

1. 无码 / 错码 / 已用码注册失败。
2. 有码注册成功且码被核销。
3. 第 6 次当月生成失败。
4. 测试通过并部署上线。
