# 野课 · 自然教育团体课程编排

北门自然教育馆的 9 人研学组从预约邮件抄录学校人数、年龄和入离场时间，再用两张表核对教具位与跨场地转场。相关课程集中在同一主题，池岸和工作室之间常排得太紧，另一所学校确认后表格里的旧余位还会继续流转。

野课接收团体需求和已开放班次，计算可执行课单，交给馆方审核占位。馆方能释放原课单，后续团体可按恢复的余位确认。班次与学校均为合成示例。

## 启动

```sh
cp .env.example .env
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl http://localhost:18394/health
```

通过 `http://localhost:18394` 的网关访问，直连后端为 `http://localhost:19394`，PostgreSQL 映射端口为 `17894`。接口合约在 `GET /openapi.json`。调用 `POST /auth/login` 并提交 `{"username":"operator","password":"operator-wangxu-demo"}`，后续请求使用 `Authorization: Bearer <token>`。

| 账号 | 演示口令 | 操作 |
| --- | --- | --- |
| viewer | viewer-wangxu-demo | 查询课程、班次余位、团体需求和课单 |
| operator | operator-wangxu-demo | 登记团体，提交 worker 编排 |
| admin | admin-wangxu-demo | 运营权限、审核占位、释放课单、读取审计 |

## 团体晨班剧本

1. 08:00 档案员读 `GET /lessons` 与 `GET /slots?day=2026-12-06`，核对课程及当天余位。
2. 08:10 核对 `GET /cohorts/HEMIAO-6`。禾苗小学团体 16 人、8–10 岁，08:50 入场、11:40 前离开，要求无台阶，偏好水与植物。
3. 08:12 运营向 `POST /cohorts/HEMIAO-6/plans` 发送空 JSON 对象，轮询 `/jobs/{id}` 取得课单编号。
4. 08:13 通过 `GET /plans/{plan_id}` 检查首排与实际选课。优先两节水主题课的初排换成 09:00 池岸观察、09:50 种子拓印，两活动间有 15 分钟，其中 12 分钟留给转场。
5. 08:20 运营登记同一时间来访的宁浦自然小组并生成候选。管理员向 `POST /plans/{禾苗课单}/book` 发送空对象，两个 26 人班次各为禾苗小学预留 16 位。
6. 08:22 宁浦课单依赖的两班因此各剩 10 位，发布时收到容量冲突。其提案保持 `review`，馆方能继续检查。
7. 08:45 禾苗接驳延期，管理员在 `POST /plans/{禾苗课单}/release` 填写 `{"reason":"禾苗小学接驳延期"}`。容量恢复，管理员可重新发布宁浦课单。
8. 09:00 核对 `GET /plans?state=booked`，并向学校发出账号系统之外的课单通知。

## 周末批量确认

候团集中确认时，逐团发布会在同一班次上互相挤占（三所 16 人学校各自看都排得上，一起确认时第二所就余位不足）。`POST /confirmations` 提交 `{"day":"2026-12-06"}`，为当天所有已登记且尚无生效课单的团体出一张能一起兑现的确认名单：按团体编号顺序，用与单独编排相同的适配分和次序规则，对照当前余位逐团重排两节连课（三节连课的团体回退到精确搜索）；整团有座即直接落订并当场扣减余位，排不下的团体在 `blocked` 里标明卡住的班次、剩余与所需座位，或因访问时段、年龄、无障碍、转场条件报 `unschedulable`。已订课单一律不动，其占位计入余位。

前几轮给学校看过的待审单（`review`）不保留优先权、不占座位，批量确认按最新余位重排以多接团；旧待审单保留可查，但被拒团体之后仍可单独发布（发布时会重新校验容量与条件），已确认的团体再发布会收到“团体已有生效课单”。

同一天只保留一份生效名单。同批重试（期间没有任何占位或登记变化）直接沿用原名单，不重复占座；期间发生释放、单独接团或新团体登记都会推进当天容量版本，旧名单作废（`superseded`），下次调用按最新余位出新名单。已确认团的课单与占位不受重算影响，不会被误删。回读接口：`GET /confirmations?day=` 列出当天全部批次，`GET /confirmations/{id}` 读取某批每团接没接和所排班次（含已作废批次），`GET /cohorts/{code}/confirmation` 查单个团体最近一次名单结果。

容量版本行同时是当天所有容量变更（预订、释放、登记、批量确认）的互斥锁，先取版本行再锁团体与班次，并发确认只算一次、其余沿用。300 个候团、100 个班次的名单在 3 秒内算出，可用 `docker compose exec -T backend python -m scripts.bench_confirm` 复核（脚本先造数、校验联合可兑现与重试沿用，再清理）。

## 首排、重排和容量口径

排除未开放、超出访问窗口、不适龄、无台阶要求未满足及余位不足的班次。首排的学习适配分等于 (8 × 兴趣覆盖比例 + 0.6 ÷ (1 + 年龄中点距离))。覆盖比例按学校填写的标签数计算。

重排对按开始时间排列的 2–3 节组合检查课程互异、互不重叠和最短转场。可行组合按适配分之和、主题数乘 5、剩余等候分钟乘 −0.035 计算总分，同分取较早与编号字典序较小的结果。算法精确比较不超过 100 个合规候选；超过上限会返回缩短访问时段的提示。排不满请求节数时返回 `shortfall` 和已找到的最长可行建议，馆方不能直接确认。

预订时先锁定团体和目标班次，再以当前余位复核状态并一次性写入所有占位；不同团体争同一班次也经过该检查。释放保留原记录并把座位重新计入余量。课程内容和日程来自馆方预载的合成目录，演示日为 2026-12-06。当前跨场地转场分钟为固定馆内路径数据。

## 运维

| 模块 | 实现 |
| --- | --- |
| API、鉴权、审计 | FastAPI 与 JWT，`backend/main.py`、`backend/core/` |
| 业务词汇 | `domain/contracts.py` 的 `Interest`、`PlanState`；与 `migrations/011_school_groups.sql`、`migrations/012_field_itineraries.sql` 中的值同步 |
| 课程编排与占位 | `domain/itinerary_search.py`、`domain/bookings.py`、PostgreSQL 16 |
| 批量确认与容量版本 | `domain/confirmations.py`、`domain/pair_search.py`、`domain/revisions.py`、`migrations/013_confirm_batches.sql` |
| 任务与代理 | Python 3.11.2 worker、Redis 7 健康状态、Nginx 网关 |

Compose 启动 gateway、backend、worker、db、redis。运行 `docker compose ps` 确认服务，`docker compose logs backend worker` 排查。开发机安装 `backend/requirements.txt`，在 `backend/` 运行 `uvicorn main:app --reload`，另设 `DATABASE_URL`、`JWT_SECRET` 与 `REDIS_URL`。Compose 端口使用 `GATEWAY_PORT`、`BACKEND_PORT`、`DB_PORT`，自动演示数据使用 `SEED_DEMO`。在共享环境部署前请改用独立口令及密钥。清理环境时使用 `docker compose down -v`。

MIT 许可。详见 [LICENSE](LICENSE)。

## 目录结构

```text
├── backend/                     FastAPI 应用、业务处理和后台任务
│   ├── main.py                  应用入口，注册 API 路由并在启动时执行数据库迁移
│   ├── Dockerfile               构建 API 和 worker 共用的 Python 镜像
│   ├── requirements.txt         Python 依赖清单
│   ├── core/                    运行配置、权限、数据库、审计与任务队列
│   │   ├── config.py            读取数据库、Redis 和应用运行配置
│   │   ├── auth_routes.py       登录和身份查询接口
│   │   ├── jobs.py              后台任务入队与状态查询
│   │   └── queue_worker.py      从 PostgreSQL 取任务，执行后记录结果并更新 Redis 心跳
│   ├── domain/                  自然教育班次、学校团体需求、行程编排及名额管理
│   │   ├── routes.py            业务 API 的路由入口
│   │   ├── cohorts.py           登记学校团体的人数、年龄和入离场时间
│   │   ├── relevance.py         计算课程与团体主题需求的相关性
│   │   ├── itinerary_search.py  在容量与转场约束下搜索可行课单
│   │   ├── pair_search.py       预计算当天可行两节组合，供批量确认逐团评分
│   │   ├── confirmations.py     候团联合确认名单：落订、幂等沿用与作废重算
│   │   ├── revisions.py         按天容量版本，兼作容量变更互斥锁
│   │   ├── bookings.py          确认占位及释放原课单的名额
│   │   ├── tasks.py             为 worker 注册本项目的异步任务
│   │   └── seed.py              准备业务演示数据
│   ├── migrations/              按编号执行的 PostgreSQL 迁移，覆盖研学班次、学校团体和行程占位
│   │   └── 001_core.sql         创建账号、审计事件和任务队列表
│   ├── scripts/                 演示环境初始化命令
│   │   ├── seed_demo.py         初始化演示账号并导入业务样例
│   │   └── bench_confirm.py     300 候团、100 班次的批量确认计时与联合校验
│   └── tests/                   批量确认端到端测试与两节搜索等价性测试
├── gateway/                     Nginx 网关配置
│   └── default.conf             转发 HTTP 请求到 API，并限制登录频率
├── .env.example                 本地启动所需的环境变量示例
└── docker-compose.yml           编排网关、API、worker、PostgreSQL 与 Redis
```
