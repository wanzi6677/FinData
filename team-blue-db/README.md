# Team Blue · 个人数据库模块演示

这是按本人负责的功能重新编写的独立示例，使用三条模拟消息。课程仓库、实际数据和其他成员代码均未包含。原项目的测试范围见[项目说明](../TeamBlue.md)。

在本目录用 Bash 或 PowerShell 运行以下命令。容器使用临时存储，禁用外部网络，不映射本机端口，仅复制示例脚本。需要 Docker 和 PostgreSQL 16 官方镜像。

```sh
docker run --rm -d --network none --name blue-db-example -e POSTGRES_HOST_AUTH_METHOD=trust postgres:16
docker cp demo.sh blue-db-example:/tmp/demo.sh
docker exec blue-db-example sh -c 'until pg_isready -h 127.0.0.1 -U postgres -q; do sleep 1; done; bash /tmp/demo.sh'
docker stop blue-db-example
```

| 验证点 | 预期结果 |
| --- | --- |
| 版本迁移 | 建表和版本记录在同一事务提交，第二次跳过相同脚本 |
| 重复入队 | 四次写入保留三个唯一事件 |
| 退避与死信 | 事件 2 等待 60 秒，提前重试不计次。事件 3 模拟三次到期失败后转入死信。仅事件 1 可投递 |
| 备份恢复 | 校验归档文件，在空库恢复，逐表比较有序 CSV |

示例只演示数据库端行为。它省略了生产者、消费端幂等、运维审批和告警调度。请仅在隔离的临时容器中运行。
