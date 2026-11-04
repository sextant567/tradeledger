"""嘉信导出（polaris/schwab.py）：同一天的先后顺序，和没处理的动作要报出来。"""
from tradeledger.journal.schwab import parse_csv

HEADER = '"Date","Action","Symbol","Description","Quantity","Price","Fees & Comm","Amount"\n'


def ordered(text: str) -> list[tuple[str, str, float]]:
    return [(str(e.trade_date), e.side, e.price) for e in sorted(parse_csv(text).executions, key=lambda e: e.sequence)]


def test_single_day_export_is_newest_first():
    # 嘉信默认新的在前：同一天先买 100、再卖 110，文件里卖在上面。整份只有一天，看不出正序倒序，按默认处理
    text = HEADER + ('"10/22/2026","Sell","NVDA","NVIDIA CORP","10","$110.00","","$1,100.00"\n'
                     '"10/22/2026","Buy","NVDA","NVIDIA CORP","10","$100.00","","-$1,000.00"\n')
    assert ordered(text) == [("2026-10-22", "buy", 100.0), ("2026-10-22", "sell", 110.0)]


def test_oldest_first_export_keeps_file_order():
    text = HEADER + ('"10/21/2026","Buy","NVDA","NVIDIA CORP","10","$100.00","","-$1,000.00"\n'
                     '"10/22/2026","Buy","NVDA","NVIDIA CORP","10","$105.00","","-$1,050.00"\n'
                     '"10/22/2026","Sell","NVDA","NVIDIA CORP","20","$110.00","","$2,200.00"\n')
    assert ordered(text) == [("2026-10-21", "buy", 100.0), ("2026-10-22", "buy", 105.0), ("2026-10-22", "sell", 110.0)]


def test_unhandled_actions_are_reported():
    text = HEADER + ('"10/22/2026","Spin-off","SOLV","SOLVENTUM CORP","25","","",""\n'
                     '"10/21/2026","Cash Merger","ACME","ACME CORP","","","","$4,500.00"\n'
                     '"10/20/2026","Qualified Dividend","MSFT","MICROSOFT CORP","","","","$9.10"\n'
                     '"10/20/2026","Buy","MSFT","MICROSOFT CORP","1","$500.00","","-$500.00"\n')
    result = parse_csv(text)
    assert [f.action for f in result.cash_flows] == ["Cash Merger", "Qualified Dividend"]
    assert len(result.warnings) == 2
    assert "SOLV" in result.warnings[0] and "Spin-off" in result.warnings[0] and "25 股" in result.warnings[0]
    assert "Cash Merger" in result.warnings[1] and "持仓股数没有跟着改" in result.warnings[1]
