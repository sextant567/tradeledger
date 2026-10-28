"""常用的银行、券商、基金、保险（方案第 5 节）：加账户时挑一个，名称、地区、类型、记法跟着填上，填余额时先给常用的币种。

这是公开的机构名单，写在代码里跟着 git 走，不在库里；库里的账户只存机构的代号（accounts.institution）。
清单里没有的照样能不挑机构、自己填名称。代号发出去以后不改（库里存着），改名的机构改叫法、把旧名字放进别名。
"""

from __future__ import annotations

from pypinyin import Style, pinyin

# 按类型给的默认记法：券商按持仓，别的按余额（10-28 起不分记法，不用了，留在清单里）。自动同步（读 Polaris）的嘉信是建库就有的那一条，不从这里加；
# 再挑嘉信加的是另一个户头
METHOD_BY_KIND = {"bank": "balance", "broker": "holdings", "fund": "balance", "wealth": "balance", "other": "balance"}

# 每组：地区、类型、常用币种，下面一行一家：(代号, 叫法, 全称, 英文, 别名[, 要改的项])
# 叫法是加账户时默认的名称；别名用来搜（旧名字、App 名字、简称）
_GROUPS = [
    ("cn", "bank", ["CNY"], [
        ("icbc", "工行", "中国工商银行", "ICBC", ["工商银行"]),
        ("abc", "农行", "中国农业银行", "Agricultural Bank of China", ["农业银行", "ABC"]),
        ("boc", "中行", "中国银行", "Bank of China", ["BOC"]),
        ("ccb", "建行", "中国建设银行", "China Construction Bank", ["建设银行", "CCB"]),
        ("bocom", "交行", "交通银行", "Bank of Communications", ["BOCOM"]),
        ("psbc", "邮储", "中国邮政储蓄银行", "Postal Savings Bank of China", ["邮储银行", "邮政", "PSBC"]),
        ("cmb", "招行", "招商银行", "China Merchants Bank", ["招商", "一卡通", "CMB"]),
        ("citic", "中信银行", "中信银行", "China CITIC Bank", ["中信"]),
        ("spdb", "浦发", "上海浦东发展银行", "SPD Bank", ["浦发银行", "SPDB"]),
        ("cib", "兴业银行", "兴业银行", "Industrial Bank", ["兴业", "CIB"]),
        ("cmbc", "民生银行", "中国民生银行", "China Minsheng Bank", ["民生", "CMBC"]),
        ("ceb", "光大银行", "中国光大银行", "China Everbright Bank", ["光大", "CEB"]),
        ("cgb", "广发银行", "广发银行", "China Guangfa Bank", ["广发", "CGB"]),
        ("pab", "平安银行", "平安银行", "Ping An Bank", ["平安"]),
        ("hxb", "华夏银行", "华夏银行", "Hua Xia Bank", ["华夏"]),
        ("czb", "浙商银行", "浙商银行", "China Zheshang Bank", ["浙商"]),
        ("cbhb", "渤海银行", "渤海银行", "China Bohai Bank", ["渤海"]),
        ("bob", "北京银行", "北京银行", "Bank of Beijing", []),
        ("bosc", "上海银行", "上海银行", "Bank of Shanghai", []),
        ("jsb", "江苏银行", "江苏银行", "Bank of Jiangsu", []),
        ("nbcb", "宁波银行", "宁波银行", "Bank of Ningbo", []),
        ("njcb", "南京银行", "南京银行", "Bank of Nanjing", []),
        ("hzb", "杭州银行", "杭州银行", "Bank of Hangzhou", []),
        ("szb", "苏州银行", "苏州银行", "Bank of Suzhou", []),
        ("qdb", "青岛银行", "青岛银行", "Bank of Qingdao", []),
        ("gzcb", "广州银行", "广州银行", "Bank of Guangzhou", []),
        ("bocd", "成都银行", "成都银行", "Bank of Chengdu", []),
        ("cscb", "长沙银行", "长沙银行", "Bank of Changsha", []),
        ("hsb", "徽商银行", "徽商银行", "Huishang Bank", []),
        ("hfb", "恒丰银行", "恒丰银行", "Hengfeng Bank", []),
        ("srcb", "上海农商银行", "上海农村商业银行", "Shanghai Rural Commercial Bank", ["上海农商行", "上农"]),
        ("bjrcb", "北京农商银行", "北京农村商业银行", "Beijing Rural Commercial Bank", ["北京农商行"]),
        ("szrcb", "深圳农商银行", "深圳农村商业银行", "Shenzhen Rural Commercial Bank", ["深圳农商行", "深农商"]),
        ("cqrcb", "重庆农商银行", "重庆农村商业银行", "Chongqing Rural Commercial Bank", ["重庆农商行", "渝农商"]),
        ("webank", "微众银行", "深圳前海微众银行", "WeBank", ["微众", "微粒贷"]),
        ("mybank", "网商银行", "浙江网商银行", "MYbank", ["网商"]),
        ("aibank", "百信银行", "中信百信银行", "CITIC aiBank", ["百信"]),
        ("xwbank", "新网银行", "四川新网银行", "XW Bank", ["新网"]),
        ("hsbc_cn", "汇丰中国", "汇丰银行（中国）", "HSBC China", ["汇丰", "HSBC"]),
        ("sc_cn", "渣打中国", "渣打银行（中国）", "Standard Chartered China", ["渣打"]),
        ("dbs_cn", "星展中国", "星展银行（中国）", "DBS China", ["星展", "DBS"]),
        ("bea_cn", "东亚中国", "东亚银行（中国）", "BEA China", ["东亚", "BEA"]),
        ("citi_cn", "花旗中国", "花旗银行（中国）", "Citibank China", ["花旗", "Citi"]),
        ("hangseng_cn", "恒生中国", "恒生银行（中国）", "Hang Seng Bank China", ["恒生"]),
        ("ocbc_cn", "华侨中国", "华侨银行（中国）", "OCBC China", ["华侨", "OCBC"]),
        ("uob_cn", "大华中国", "大华银行（中国）", "UOB China", ["大华", "UOB"]),
    ]),
    ("cn", "broker", ["CNY"], [
        ("citics", "中信证券", "中信证券", "CITIC Securities", ["中信"]),
        ("gtht", "国泰海通", "国泰海通证券", "Guotai Haitong Securities", ["国泰君安", "海通证券", "君弘"]),
        ("htsc", "华泰证券", "华泰证券", "Huatai Securities", ["华泰", "涨乐财富通"]),
        ("cmsc", "招商证券", "招商证券", "China Merchants Securities", ["招证"]),
        ("gfsec", "广发证券", "广发证券", "GF Securities", ["广发", "易淘金"]),
        ("csc", "中信建投", "中信建投证券", "China Securities", []),
        ("galaxy", "银河证券", "中国银河证券", "China Galaxy Securities", ["银河"]),
        ("swhy", "申万宏源", "申万宏源证券", "Shenwan Hongyuan Securities", ["申万"]),
        ("cicc", "中金财富", "中金财富证券", "CICC Wealth Management", ["中金", "中金公司"]),
        ("eastmoney", "东方财富证券", "东方财富证券", "Eastmoney Securities", ["东财", "东方财富"]),
        ("pasec", "平安证券", "平安证券", "Ping An Securities", ["平安"]),
        ("guosen", "国信证券", "国信证券", "Guosen Securities", ["国信"]),
        ("orient", "东方证券", "东方证券", "Orient Securities", []),
        ("ebsec", "光大证券", "光大证券", "Everbright Securities", ["光大"]),
        ("xysec", "兴业证券", "兴业证券", "Industrial Securities", ["兴业"]),
        ("cjsc", "长江证券", "长江证券", "Changjiang Securities", []),
        ("sdicsec", "国投证券", "国投证券", "SDIC Securities", ["安信证券", "安信"]),
        ("founder", "方正证券", "方正证券", "Founder Securities", ["方正"]),
        ("sinolink", "国金证券", "国金证券", "Sinolink Securities", ["国金", "佣金宝"]),
        ("zts", "中泰证券", "中泰证券", "Zhongtai Securities", ["中泰", "齐鲁证券"]),
        ("glms", "国联民生", "国联民生证券", "Guolian Minsheng Securities", ["国联证券", "民生证券"]),
        ("stocke", "浙商证券", "浙商证券", "Zheshang Securities", ["浙商"]),
        ("dwzq", "东吴证券", "东吴证券", "Soochow Securities", ["东吴"]),
        ("ctsec", "财通证券", "财通证券", "Caitong Securities", ["财通"]),
        ("cgws", "长城证券", "长城证券", "Great Wall Securities", []),
        ("hx168", "华西证券", "华西证券", "Huaxi Securities", []),
        ("gyzq", "国元证券", "国元证券", "Guoyuan Securities", []),
        ("hazq", "华安证券", "华安证券", "Huaan Securities", []),
        ("dxzq", "东兴证券", "东兴证券", "Dongxing Securities", []),
        ("cindasc", "信达证券", "信达证券", "Cinda Securities", []),
        ("tfzq", "天风证券", "天风证券", "Tianfeng Securities", []),
        ("nesc", "东北证券", "东北证券", "Northeast Securities", []),
        ("fcsc", "第一创业", "第一创业证券", "First Capital Securities", ["一创"]),
        ("hwabao", "华宝证券", "华宝证券", "Hwabao Securities", []),
        ("bocichina", "中银证券", "中银证券", "BOC International (China)", ["中银国际证券", "中银"]),
    ]),
    ("cn", "fund", ["CNY"], [
        ("alipay", "支付宝", "蚂蚁基金（支付宝）", "Ant Fund", ["蚂蚁基金", "蚂蚁财富", "余额宝"]),
        ("licaitong", "理财通", "腾讯理财通（微信）", "Tencent Wealth", ["微信", "零钱通", "腾安基金"]),
        ("ttfund", "天天基金", "天天基金", "Tiantian Fund", ["东方财富"]),
        ("jdjr", "京东金融", "京东金融", "JD Finance", ["京东", "肯特瑞"]),
        ("qieman", "且慢", "且慢（盈米基金）", "Qieman", ["盈米"]),
        ("xqfund", "雪球基金", "雪球基金", "Snowball Fund", ["雪球", "蛋卷"]),
        ("howbuy", "好买基金", "好买基金", "Howbuy", ["好买"]),
        ("lufax", "陆金所", "陆金所（陆基金）", "Lufax", ["陆基金"]),
        ("duxiaoman", "度小满", "度小满理财", "Du Xiaoman Financial", ["百度"]),
    ]),
    # 基金公司自己的 App（直销）
    ("cn", "fund", ["CNY"], [
        ("efund", "易方达", "易方达基金", "E Fund Management", []),
        ("chinaamc", "华夏基金", "华夏基金", "China Asset Management", ["ChinaAMC"]),
        ("southern", "南方基金", "南方基金", "China Southern Asset Management", ["南方"]),
        ("gffund", "广发基金", "广发基金", "GF Fund Management", ["广发"]),
        ("cuam", "汇添富", "汇添富基金", "China Universal Asset Management", ["添富"]),
        ("fullgoal", "富国基金", "富国基金", "Fullgoal Fund Management", []),
        ("tianhong", "天弘基金", "天弘基金", "Tianhong Asset Management", ["天弘"]),
        ("harvest", "嘉实基金", "嘉实基金", "Harvest Fund Management", ["嘉实"]),
        ("bosera", "博时基金", "博时基金", "Bosera Asset Management", ["博时"]),
        ("cmfund", "招商基金", "招商基金", "China Merchants Fund", ["招商"]),
        ("penghua", "鹏华基金", "鹏华基金", "Penghua Fund Management", ["鹏华"]),
        ("icbccs", "工银瑞信", "工银瑞信基金", "ICBC Credit Suisse Asset Management", ["工银"]),
        ("zofund", "中欧基金", "中欧基金", "Zhong Ou Asset Management", ["中欧"]),
        ("igwfund", "景顺长城", "景顺长城基金", "Invesco Great Wall Fund Management", []),
        ("aegonind", "兴证全球", "兴证全球基金", "Aegon-Industrial Fund Management", ["兴全"]),
        ("bocomsch", "交银施罗德", "交银施罗德基金", "Bank of Communications Schroder Fund Management", ["交银"]),
        ("yinhua", "银华基金", "银华基金", "Yinhua Fund Management", ["银华"]),
        ("dcfund", "大成基金", "大成基金", "Dacheng Fund Management", ["大成"]),
        ("gtfund", "国泰基金", "国泰基金", "Guotai Asset Management", []),
        ("huaan", "华安基金", "华安基金", "Huaan Fund Management", []),
        ("ccbpf", "建信基金", "建信基金", "CCB Principal Asset Management", ["建信"]),
        ("htpb", "华泰柏瑞", "华泰柏瑞基金", "Huatai-PineBridge Investments", ["华泰"]),
        ("jpmcn", "摩根基金", "摩根基金（中国）", "J.P. Morgan Asset Management (China)", ["上投摩根", "摩根"]),
        ("dfham", "东方红", "东证资管（东方红）", "Shanghai Orient Securities Asset Management", ["东证资管"]),
        ("bocim", "中银基金", "中银基金", "Bank of China Investment Management", ["中银"]),
        ("abcca", "农银汇理", "农银汇理基金", "ABC-CA Fund Management", ["农银"]),
        ("pafund", "平安基金", "平安基金", "Ping An Fund Management", ["平安"]),
        ("lionfund", "诺安基金", "诺安基金", "Lion Fund Management", ["诺安"]),
        ("wjfund", "万家基金", "万家基金", "Wanjia Asset Management", ["万家"]),
    ]),
    ("cn", "wealth", ["CNY"], [
        ("chinalife", "中国人寿", "中国人寿保险", "China Life", ["国寿"]),
        ("pingan", "中国平安", "中国平安保险", "Ping An Insurance", ["平安人寿", "平安"]),
        ("cpic", "太平洋保险", "中国太平洋保险", "CPIC", ["太保"]),
        ("taikang", "泰康", "泰康保险", "Taikang Insurance", ["泰康人寿"]),
        ("ncl", "新华保险", "新华人寿保险", "New China Life", ["新华人寿"]),
        ("picc", "中国人保", "中国人民保险", "PICC", ["人保"]),
        ("taiping", "中国太平", "中国太平保险", "China Taiping Insurance", ["太平人寿", "太平"]),
        ("aia_cn", "友邦中国", "友邦人寿", "AIA China", ["友邦", "AIA"]),
        ("sunshine", "阳光保险", "阳光保险", "Sunshine Insurance", ["阳光"]),
        ("dajia", "大家保险", "大家保险", "Dajia Insurance", ["安邦"]),
        ("funde", "富德生命", "富德生命人寿", "Funde Sino Life", ["生命人寿"]),
        ("citicpru", "中信保诚", "中信保诚人寿", "CITIC-Prudential Life", ["保诚"]),
        ("cigna_cmb", "招商信诺", "招商信诺人寿", "Cigna & CMB Life Insurance", ["招商"]),
        ("icbcaxa", "工银安盛", "工银安盛人寿", "ICBC-AXA Life", ["工银"]),
    ]),
    ("hk", "bank", ["HKD", "USD", "CNY"], [
        ("hsbc_hk", "汇丰香港", "香港上海汇丰银行", "HSBC Hong Kong", ["汇丰", "HSBC", "卓越理财"]),
        ("bochk", "中银香港", "中国银行（香港）", "Bank of China (Hong Kong)", ["中银", "BOCHK"]),
        ("hangseng", "恒生银行", "恒生银行", "Hang Seng Bank", ["恒生"]),
        ("sc_hk", "渣打香港", "渣打银行（香港）", "Standard Chartered Hong Kong", ["渣打"]),
        ("bea", "东亚银行", "东亚银行", "Bank of East Asia", ["东亚", "BEA"]),
        ("citi_hk", "花旗香港", "花旗银行（香港）", "Citibank Hong Kong", ["花旗", "Citi"]),
        ("dbs_hk", "星展香港", "星展银行（香港）", "DBS Hong Kong", ["星展", "DBS"]),
        ("cmb_hk", "招行香港", "招商银行香港分行", "China Merchants Bank Hong Kong Branch", ["招商银行", "一卡通", "CMB"]),
        ("cmbwl", "招商永隆", "招商永隆银行", "CMB Wing Lung Bank", ["永隆"]),
        ("icbc_asia", "工银亚洲", "中国工商银行（亚洲）", "ICBC (Asia)", ["工银", "工行"]),
        ("ccb_asia", "建银亚洲", "中国建设银行（亚洲）", "China Construction Bank (Asia)", ["建行"]),
        ("bocom_hk", "交行香港", "交通银行（香港）", "Bank of Communications (Hong Kong)", ["交行"]),
        ("cncbi", "中信银行国际", "中信银行（国际）", "China CITIC Bank International", ["中信"]),
        ("ncb", "南洋商业银行", "南洋商业银行", "Nanyang Commercial Bank", ["南商"]),
        ("dahsing", "大新银行", "大新银行", "Dah Sing Bank", ["大新"]),
        ("chonghing", "创兴银行", "创兴银行", "Chong Hing Bank", ["创兴"]),
        ("fubon_hk", "富邦香港", "富邦银行（香港）", "Fubon Bank (Hong Kong)", ["富邦"]),
        ("cmbc_hk", "民生香港", "中国民生银行香港分行", "China Minsheng Bank Hong Kong Branch", ["民生"]),
        ("ocbc_hk", "华侨银行香港", "华侨银行（香港）", "OCBC Bank (Hong Kong)", ["华侨永亨", "永亨", "OCBC"]),
        ("za", "众安银行", "众安银行", "ZA Bank", ["众安", "虚拟银行"]),
        ("airstar", "天星银行", "天星银行", "Airstar Bank", ["虚拟银行"]),
        ("welab", "汇立银行", "汇立银行", "WeLab Bank", ["虚拟银行"]),
        ("livi", "理慧银行", "理慧银行", "livi bank", ["虚拟银行"]),
        ("antbank", "蚂蚁银行", "蚂蚁银行（香港）", "Ant Bank (Hong Kong)", ["虚拟银行"]),
        ("mox", "Mox", "Mox Bank", "Mox Bank", ["虚拟银行"]),
        ("paob", "平安壹账通银行", "平安壹账通银行（香港）", "PAO Bank", ["虚拟银行"]),
        ("fusion", "富融银行", "富融银行", "Fusion Bank", ["虚拟银行"]),
    ]),
    ("hk", "broker", ["HKD", "USD"], [
        ("futu", "富途", "富途证券", "Futu Securities", ["富途牛牛", "moomoo"]),
        ("tiger_hk", "老虎", "老虎证券（香港）", "Tiger Brokers (HK)", ["老虎证券", "Tiger"]),
        ("longbridge_hk", "长桥", "长桥证券（香港）", "Longbridge Securities", ["长桥证券", "Longbridge"]),
        ("ibkr_hk", "盈透香港", "盈透证券（香港）", "Interactive Brokers Hong Kong", ["盈透", "IBKR", "IB"]),
        ("vcl", "华盛", "华盛证券", "Valuable Capital", ["华盛通"]),
        ("webull_hk", "微牛香港", "微牛证券（香港）", "Webull Securities (HK)", ["微牛", "Webull"]),
        ("snowball", "雪盈", "雪盈证券", "Snowball Securities", ["雪球"]),
        ("phillip_hk", "辉立香港", "辉立证券（香港）", "Phillip Securities (HK)", ["辉立"]),
        ("brightsmart", "耀才", "耀才证券", "Bright Smart Securities", []),
        ("chief", "致富", "致富证券", "Chief Securities", []),
        ("boci", "中银国际", "中银国际证券", "BOCI Securities", ["中银"]),
        ("cmbi", "招银国际", "招银国际证券", "CMB International Securities", ["招商银行", "CMBI"]),
        ("cmsc_hk", "招证香港", "招商证券（香港）", "China Merchants Securities (HK)", ["招商证券"]),
        ("htfh", "华泰香港", "华泰金融控股（香港）", "Huatai Financial Holdings (Hong Kong)", ["华泰"]),
        ("eddid", "艾德", "艾德证券期货", "Eddid Securities and Futures", []),
        ("usmart", "盈立", "盈立证券", "uSMART Securities", ["uSMART"]),
    ]),
    ("hk", "fund", ["HKD", "USD"], [
        ("fsmone_hk", "FSMOne 香港", "FSMOne（奕丰香港）", "FSMOne Hong Kong", ["奕丰", "iFAST"]),
    ]),
    ("hk", "wealth", ["HKD", "USD"], [
        ("aia_hk", "友邦香港", "友邦保险（香港）", "AIA Hong Kong", ["友邦", "AIA"]),
        ("pru_hk", "保诚香港", "保诚保险（香港）", "Prudential Hong Kong", ["保诚", "Prudential"]),
        ("manulife_hk", "宏利香港", "宏利（香港）", "Manulife Hong Kong", ["宏利", "Manulife"]),
        ("axa_hk", "安盛香港", "安盛（香港）", "AXA Hong Kong", ["安盛", "AXA"]),
        ("fwd_hk", "富卫香港", "富卫（香港）", "FWD Hong Kong", ["富卫", "FWD"]),
        ("chinalife_os", "国寿海外", "中国人寿（海外）", "China Life Insurance (Overseas)", ["中国人寿"]),
        ("sunlife_hk", "永明香港", "永明金融（香港）", "Sun Life Hong Kong", ["永明", "Sun Life"]),
        ("ctflife", "周大福人寿", "周大福人寿", "CTF Life", ["富通保险", "FTLife"]),
        ("yflife", "万通保险", "万通保险", "YF Life", ["万通"]),
        ("boclife", "中银人寿", "中银集团人寿", "BOC Life", ["中银"]),
    ]),
    ("us", "bank", ["USD"], [
        ("chase", "大通", "摩根大通银行", "Chase", ["JPMorgan", "摩根大通"]),
        ("bofa", "美国银行", "美国银行", "Bank of America", ["BoA", "美银"]),
        ("wells", "富国银行", "富国银行", "Wells Fargo", ["富国"]),
        ("citi_us", "花旗美国", "花旗银行（美国）", "Citibank", ["花旗", "Citi"]),
        ("capone", "第一资本", "第一资本", "Capital One", []),
        ("eastwest", "华美银行", "华美银行", "East West Bank", ["华美"]),
        ("cathay", "国泰银行", "国泰银行（美国）", "Cathay Bank", []),
    ]),
    ("us", "broker", ["USD"], [
        ("schwab", "嘉信", "嘉信理财", "Charles Schwab", ["Schwab", "TD Ameritrade"]),
        ("fidelity", "富达", "富达投资", "Fidelity", []),
        ("vanguard", "先锋领航", "先锋领航", "Vanguard", []),
        ("ibkr_us", "盈透美国", "盈透证券（美国）", "Interactive Brokers LLC", ["盈透", "IBKR", "IB"]),
        ("firstrade", "第一证券", "第一证券", "Firstrade", []),
        ("moomoo_us", "moomoo 美国", "Moomoo（美国）", "Moomoo Financial", ["富途", "moomoo"]),
        ("webull_us", "微牛美国", "微牛（美国）", "Webull Financial", ["微牛", "Webull"]),
        ("robinhood", "Robinhood", "Robinhood", "Robinhood", []),
        ("etrade", "E*TRADE", "E*TRADE（摩根士丹利）", "E*TRADE from Morgan Stanley", ["摩根士丹利"]),
        ("merrill", "美林", "美林（Merrill Edge）", "Merrill Edge", ["Merrill"]),
    ]),
    ("sg", "bank", ["SGD", "USD"], [
        ("dbs", "星展", "星展银行", "DBS Bank", ["DBS"]),
        ("posb", "POSB", "POSB 储蓄银行", "POSB", ["星展"]),
        ("ocbc", "华侨银行", "华侨银行", "OCBC Bank", ["华侨", "OCBC"]),
        ("uob", "大华银行", "大华银行", "UOB", ["大华"]),
        ("sc_sg", "渣打新加坡", "渣打银行（新加坡）", "Standard Chartered Singapore", ["渣打"]),
        ("citi_sg", "花旗新加坡", "花旗银行（新加坡）", "Citibank Singapore", ["花旗", "Citi"]),
        ("hsbc_sg", "汇丰新加坡", "汇丰银行（新加坡）", "HSBC Singapore", ["汇丰", "HSBC"]),
        ("maybank_sg", "马来亚银行", "马来亚银行（新加坡）", "Maybank Singapore", ["Maybank"]),
        ("boc_sg", "中行新加坡", "中国银行新加坡分行", "Bank of China Singapore", ["中国银行"]),
        ("trust", "Trust", "Trust Bank", "Trust Bank", ["数字银行"]),
    ]),
    ("sg", "broker", ["SGD", "USD"], [
        ("tiger_sg", "老虎新加坡", "老虎证券（新加坡）", "Tiger Brokers (Singapore)", ["老虎", "Tiger"]),
        ("moomoo_sg", "moomoo 新加坡", "Moomoo（新加坡）", "Moomoo Financial Singapore", ["富途", "moomoo"]),
        ("ibkr_sg", "盈透新加坡", "盈透证券（新加坡）", "Interactive Brokers Singapore", ["盈透", "IBKR", "IB"]),
        ("longbridge_sg", "长桥新加坡", "长桥证券（新加坡）", "Longbridge Securities (Singapore)", ["长桥"]),
        ("webull_sg", "微牛新加坡", "微牛（新加坡）", "Webull Securities (Singapore)", ["微牛", "Webull"]),
        ("phillip_sg", "辉立新加坡", "辉立证券（新加坡）", "Phillip Securities", ["辉立", "POEMS"]),
        ("saxo_sg", "盛宝", "盛宝（新加坡）", "Saxo Markets Singapore", ["Saxo"]),
        ("fsmone", "FSMOne", "FSMOne（奕丰）", "FSMOne", ["奕丰", "iFAST"]),
    ]),
    ("sg", "fund", ["SGD", "USD"], [
        ("endowus", "Endowus", "Endowus", "Endowus", []),
        ("syfe", "Syfe", "Syfe", "Syfe", []),
        ("stashaway", "StashAway", "StashAway", "StashAway", []),
    ]),
    ("sg", "wealth", ["SGD", "USD"], [
        ("ge_sg", "大东方", "大东方人寿", "Great Eastern", ["Great Eastern"]),
        ("pru_sg", "保诚新加坡", "保诚保险（新加坡）", "Prudential Singapore", ["保诚", "Prudential"]),
        ("aia_sg", "友邦新加坡", "友邦保险（新加坡）", "AIA Singapore", ["友邦", "AIA"]),
    ]),
    # 其他地方的写上在哪（place），页面上写成「其他 · 澳门」
    ("other", "bank", ["MOP", "HKD"], [
        ("boc_mo", "中银澳门", "中国银行澳门分行", "Bank of China Macau", ["中国银行", "澳门"], {"place": "澳门"}),
        ("bnu", "大西洋银行", "大西洋银行", "BNU", ["澳门"], {"place": "澳门"}),
        ("icbc_mo", "工银澳门", "中国工商银行（澳门）", "ICBC (Macau)", ["工银", "澳门"], {"place": "澳门"}),
        ("wise", "Wise", "Wise", "Wise", ["TransferWise", "多币种"],
         {"place": "多地", "currencies": ["USD", "HKD", "SGD", "EUR", "GBP"]}),
    ]),
]


def _pinyin(text: str) -> str | None:
    """拼音，用来搜：一个字一段、空格隔开，多音字用 / 隔开（长桥 → zhang/chang qiao）；不是汉字的不管，没有汉字的是 None。"""
    readings = pinyin(text, style=Style.NORMAL, heteronym=True, errors="ignore")
    return " ".join("/".join(dict.fromkeys(r)) for r in readings) or None


def _build() -> list[dict]:
    out = []
    for region, kind, currencies, rows in _GROUPS:
        for row in rows:
            id_, short, name, en, aliases, *more = row
            item = {"id": id_, "short": short, "name": name, "en": en, "region": region, "kind": kind,
                    "method": METHOD_BY_KIND[kind], "currencies": currencies, "aliases": aliases, "place": None}
            if more:
                item.update(more[0])
            item["pinyin"] = list(dict.fromkeys(p for p in map(_pinyin, [short, name, *aliases]) if p))
            out.append(item)
    return out


INSTITUTIONS: list[dict] = _build()
BY_ID: dict[str, dict] = {i["id"]: i for i in INSTITUTIONS}


def get(id_: str | None) -> dict | None:
    return BY_ID.get(id_) if id_ else None
