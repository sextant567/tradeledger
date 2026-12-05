# TradeLedger

个人的贷款、账户、换汇和跨境汇款账本：网站和库跑在家里的 r76s（OpenWrt 路由器，192.168.2.1）的 Docker 里（`compose.yaml`，11-27 从 Mac 搬过去的），页面是 http://192.168.2.1:8100，库是容器里的 PG 18（`tradeledger` 库、`tradeledger` 角色，密码在 r76s 的 `/opt/tradeledger/secrets`，5432 只绑局域网）。Mac 上 Postgres.app 里的 `tradeledger` 库和角色 11-27 删了（删前从 r76s 备份到 `data/backups/`，恢复过一遍是好的），Mac 上只剩编的库用的 `tradeledger_demo`（从 SQLite 换到 PG 见 [docs/postgres.md](docs/postgres.md)）。方案见 [docs/design.md](docs/design.md)。

## 规矩

- 分析、总结、对话都用简体中文
- **和 Polaris 没有关系**（`~/projects/polaris`，12-05 定的）：不读写那个文件夹，不 import 它的代码，不读它的研究结论，什么都不往它那边写。
  交易日志 11-03 从 Polaris 搬过来了（方案第 21 节），成交、持仓、账户、净值都只在这里；嘉信那条的记法叫 `journal`，净值直接读交易日志的快照（12-05 以前叫 `polaris`、抄一份进 `polaris_reads`，都删了）
- **记忆里不记金额、账户明细、贷款条款**：只记做法、偏好和没定的事。真实数据只在库里
- 数据、原始文件不进 git：`data/`、`inbox/` 永远不进 git。代码推到 GitHub 私有仓库，里面只有代码、
  方案和编的例子（10-24 定的）。临时文件用完就删。数据目录放哪、备份拷到哪不设规矩（11-13 定的）
- 例外：「对话」页签把用户说的话、账户和贷款的名称发给「设置」页签上填的接口地址（10-26 定的发给智谱，10-28 加了千问云，
  10-28 夜里改成只填一个接口地址和 key、不分是哪家的，方案第 19、20 节；发给哪家用户定）。接口地址和 key 存在库里，不进 git。测试和检查页面用编好的模型回答，不调真模型；只有比模型的 `scripts/chat_eval.py` 真调，发出去的只有编的库和编的话。
  11-27 对话改成 agent：问数时模型用看数的工具（`get_` 开头）看账本算好的数（余额、持仓、盈亏、净资产、流水……），看了再回答、
  用 `show` 自己排卡片和图，这些数也发给这个接口（以前模型看不到数）；只在它调了才给，账本的情况里照旧不写余额。
  11-28 飞书上发的截图也发给这个接口：「设置」页签挑的看图的模型（没挑的用默认模型）先把图里的字抄出来（像卡号的只留后四位），
  抄的字再像一句话那样走对话；图不存，抄的字存在会话里
- 第二个例外：「交易」页签点了 AI 复盘才把那段时间每笔交易的代码、盈亏、标签和笔记发给同一个接口（11-03 定的）。导入、重算都不发
- 第三个例外：飞书（方案第 26 节，11-27 定的，换掉了同一天的 QQ）：在手机飞书上给「账房」说的话、回的卡片、问数的数（余额、净资产、盈亏）
  和每天早上推的提醒、休息日推的「本周账户核对」（常用账户按流水算的余额、要扣的不够的金额、中转账户剩着的钱，12-05 定的，方案第 28 节；以前是每月 1–7 号带上个月底的余额）都经过飞书（字节）的服务器；11-28 起发给账房的截图、
  券商导出的交易记录文件也是（取消息里的图、文件要应用开读消息的权限：`im:message:readonly` 这类任一个，不是 `im:resource`）。文件不认是哪家的、不发给模型：问是哪个账户的，点了照网页「导入交易记录」导入。常驻的服务用飞书 SDK 的长连接主动连出去，不开端口、不开公网；App ID、App Secret 在「设置」页签填，
  存在库里 settings 的 `feishu`（整页的数里没有它），和模型的 key 一样别在对话里要、别读出来。测试用本机编的飞书；只有常驻的服务真连，
  检查页面（`TRADELEDGER_FAKE_MARKET`）不连。一个应用几处连着，飞书随便挑一条推：开发预览别连真的 App ID
- 第一次导入：读 `inbox/` 里的文件，先整理成「要导入的」清单（每条写来源文件和页码）给用户确认，确认了才写进库
- 不存完整账号、卡号、身份证号，账户只存名称和可选的后四位
- 电脑时钟是美东，用户按北京时间作息；贷款、汇款的日期按北京时间算
- 页面上的字照 [docs/terms.md](docs/terms.md) 的术语写（12-05 定的，方案第 30 节）：表头、指标、类型、状态、按钮一个概念一个名字，用金融产品的说法；说明写短、不解释术语；对话里模型和账房的话照旧口语
- 页面样式只用 `frontend/src/styles.css` 的变量和组件类（文件开头写了规矩：控件两档高度、字号、数字字体、间距），不在页面里写颜色、字号。全站的对话框、下拉、日期、文字框、多选、提示用 Mantine（`theme.tsx` 接这些变量，只引要用的组件的样式，不引它的全局样式；弹层画在 body 下面，页面里的样式进不去，接全站样子的写在 `mantine.css`），图用 ECharts（`echart.tsx`；K 线 11-27 和日线分析一起删了，lightweight-charts 也去掉了），排序的表用 TanStack Table，日记用 Tiptap；能用现成的不手写（11-04 定的，11-05 定全站都换）；`table`、`th, td` 的样式会进日历里的表，`mantine.css` 里还原了；怎么算的这类说明放标题旁边的 ⓘ（`ui.tsx` 的 `Info`），不在卡片底下堆字；ⓘ 只写一句看数时会误会的（公式、标题看得出的、旁边已经写了的、设置页的说明都不加，12-05 删过一遍），细节写进方案，页面上已经列了的不再加点开的「明细」（12-05 定的）；不加 `.info` 这种不带范围的通用类名（撞过提醒的级别，提醒条整行没了）；改了页面在 1440、1024、768、375 四种宽度下查，深色、浅色都看，对话框和展开的行都点开，编的库（`scripts/demo_data.py`）里没有的情况先补上再查

## 怎么跑

- 测试：`uv run pytest`（一次起一个临时的 PG 实例，用 Postgres.app 的 `initdb`，不用开着 5432；每个测试一个库，测完删，不碰真库）
- 页面：`cd frontend && npm run build`，打包到 `frontend/dist`，由 `tradeledger/server.py` 在 8100 端口一起给出去；
  开发时 `npm run dev`（5173，接口转给本机 8101 上编的库的服务，先起 `.claude/launch.json` 的 `tradeledger-demo`）
- 常驻：只在 r76s 上跑（Docker，`compose.yaml`）。发布用 `scripts/deploy.sh`：把当前提交打包传上去，在服务器上构建镜像、换掉服务的容器，
  起不来回到上一版；库在 r76s 的 `pgdata` 卷上，发布不动它（`ssh root@192.168.2.1`，钥匙配好了）。Mac 上不再跑常驻（11-27 卸掉了 launchd，
  launchd 的脚本和 `run.sh` 也删了）：同一个飞书应用两处连着，飞书随便挑一条推
- 本机的脚本连真库（导入、比模型这些）：设 `TRADELEDGER_DB="host=192.168.2.1 dbname=tradeledger user=tradeledger"`（或者给 `--db`），密码放 `~/.pgpass`
  （用户自己从 r76s 的 `/opt/tradeledger/secrets/app_pgpass` 抄那一行，主机 `db` 换成 `192.168.2.1`；别读出来、别写进命令行）。没写 `TRADELEDGER_DB` 的不连任何库、直接报错：免得连错库，或者在本机又起一个连真库、连飞书的服务
- 检查页面别用真库：`uv run python scripts/demo_data.py`（删掉重建 5432 上的 `tradeledger_demo`，归 `tradeledger_demo` 角色，它连不了真库；交易页要看哪个账户都没传过的样子，加 `--no-journal`），再用 `.claude/launch.json` 的 `tradeledger-demo`
  （`TRADELEDGER_DB="dbname=tradeledger_demo user=tradeledger_demo" TRADELEDGER_FAKE_MARKET=1`，交易日志的行情也是编的、不联网，在 8101 端口，r76s 的 8100 是常驻服务的真库），用完 `uv run python scripts/demo_data.py --drop`
- 交易日志（方案第 21 节，口径见 `docs/journal.md`）：页面「设置」页签「导入交易记录」传券商的导出，第一次要从开户起连续导出，嘉信的净值才换成日志算的。真实数据不写进代码、提交和文档；
  AMP 在账本里一直照月结单填权益（历史的补齐），交易日志以后收 CQG Desktop 导出的逐笔成交（12-05 定的），导出还没人看过，解析没做；
  以前的成交 12-05 从月结单 PDF 一次补（`scripts/import_amp.py`，先 `--dry-run`；PDF 只用这一次，网页、飞书不收），交易页是期货的那一套
- 第一次导入：清单写成 JSON 放 `inbox/`，先 `uv run python -m tradeledger.importer inbox/清单.json --dry-run`（连真库，要设 `TRADELEDGER_DB`），用户确认后再去掉 `--dry-run`
- 配置都在页面的「设置」页签（10-28 晚上定的，改了 10-26「页面上不做填 key 的地方」）：对话用的一个接口地址和 key（兼容 OpenAI
  的都行，不分是哪家的）、默认模型、思考强度（低、高发 OpenAI 的 `reasoning_effort`），存在库里 settings 的
  `llm`、`chat_model`、`chat_reasoning`；每句都按库里现在的发，
  不用重启。以前的 `data/llm.json`、`data/glm.key` 已经搬进真库，不再读，环境变量的 key 也不认了。新会话用默认模型，对话页输入框里
  换的只换那一个会话（`chats` 的 `model`）；模型列表服务一天取一次。key 是用户自己填的，别在对话里要、别读出来（别查真库 settings 的 `llm`）；检查页面要下拉、要「试一下」的，
  在编的库的设置页填假 key，接口地址填本机的（连不上的 `http://127.0.0.1:9/v1`，或者本机起一个假的 `/models`），别往真的平台发
- 比模型：`uv run python scripts/chat_eval.py [--model deepseek-v4.1-flash] [--reasoning low]`，21 句编的话一句一个新会话，
  看草稿对不对、一句几秒；接口地址、key、默认模型、思考只读地读真库设置页上填的（只读连接，不升级；真库在 r76s 上，`TRADELEDGER_DB` 或 `--db` 指过去，见上面），编的库是 5432 上的临时库、跑完删
- 备份：`scripts/backup.sh <目录>`（ssh 到 r76s，在库容器里 `pg_dump`，只导 `tradeledger`，导到这台电脑的目录，服务开着也能跑）。Mac 上 Postgres.app 只放编的库，角色是 `scripts/pg_setup.sh` 建的；
  `psql`、`pg_dump` 在 `/Applications/Postgres.app/Contents/Versions/18/bin`，不在 PATH 上
