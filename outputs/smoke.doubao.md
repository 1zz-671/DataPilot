# DataPilot 订单问数评测

规划器 **doubao-seed-2-1-lite-260915** · 模拟数据 · 上海日期 2026-10-03 · 金额单位为元

运行编号 `20261223T115351Z-smoke.doubao-1ab418a8`，计划 1 题，实际请求 1 题。

退款口径检查已启用，调整的题目为 无。分数反映检查后的系统输出。


以下分母为已请求题数，包含请求失败。

| 类型 | 严格匹配 | 业务正确 |
|---|---:|---:|
| 查数 | 1/1 | 1/1 |
| 合计 | 1/1 | 1/1 |

## 逐题核对

| 编号 | 问题 | 预期 | 实际 | 判定 |
|---|---|---|---|---|
| Q01 | 2026 年 9 月支付销售额是多少？ | 合计 395.01 | 合计 395.01 | 通过 |

## 故障注入实验

单独执行预先构造的错误关联 SQL，验证评测器能否识别错误。此实验独立于规划器成绩。


订单 2 支付 100 元，分两次退款 10 元和 15 元。直接关联会把支付额计两次。只筛本月支付订单还会漏掉 8 月订单在 9 月退的 5 元。净额查询分别按支付时间和退款时间取数后汇总。

```sql
SELECT sum(o.paid_cents - coalesce(r.cents,0))
FROM orders o LEFT JOIN refunds r ON r.order_id=o.id
    AND r.refunded_at >= :start AND r.refunded_at < :end
WHERE o.paid_at >= :start AND o.paid_at < :end
    AND (:target IS NULL OR o.id=:target)
```
