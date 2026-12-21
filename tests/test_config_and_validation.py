import pytest

from tradebot.backtest import CostModel, RiskRules, parameter_stability, walk_forward
from tradebot.bots import load_config
from tradebot.bots.config import parse_config
from tradebot.cli import main


def test_example_config_loads():
    cfg = load_config("config/bots.example.yaml")
    assert cfg.mode == "paper"
    assert [b.name for b in cfg.bots] == ["ETH_MA_SAFE", "BTC_VB", "ETH_VB", "BTC_MA", "ETH_MA", "BTC_RSI", "ETH_RSI"]
    b = cfg.bot("ETH_MA")
    assert b.market == "KRW-ETH" and b.strategy == "ma_cross" and b.params == {"short": 20, "long": 60}
    assert b.risk.stop_loss_pct == 12 and all(x.enabled for x in cfg.bots)
    assert cfg.bot("ETH_MA_SAFE").risk.trailing_stop_pct == 10 and cfg.bot("ETH_MA_SAFE").risk.position_pct == 30
    assert cfg.cost.fee_rate == 0.0005 and cfg.cost.slippage == 0.0005 and cfg.criteria.min_profit_factor == 1.3


@pytest.mark.parametrize("bad", [
    {"bots": [{"name": "A", "market": "KRW-BTC", "budget": 10000, "strategy": {"name": "x"}}]},
    {"bots": [{"name": "A", "market": "KRW-BTC", "budget": 1000, "strategy": {"name": "volatility_breakout"}}]},
    {"bots": [{"name": "A", "market": "KRW-BTC", "budget": 10000, "strategy": {"name": "volatility_breakout"}}] * 2},
    {"mode": "real", "bots": []},
])
def test_invalid_config(bad):
    with pytest.raises(ValueError):
        parse_config(bad)


def test_parameter_stability(random_candles):
    out = parameter_stability(random_candles, "volatility_breakout", {"k": 0.5}, 1_000_000, CostModel(), RiskRules())
    assert [(r["param"], round(r["value"], 2)) for r in out["rows"]] == [("k", 0.4), ("k", 0.6)]
    assert isinstance(out["passed"], bool)


def test_walk_forward(random_candles):
    wf = walk_forward(random_candles, "volatility_breakout", {"k": [0.3, 0.5, 0.7]}, 1_000_000, CostModel(), RiskRules(),
                      train_bars=300, test_bars=100)
    assert len(wf["folds"]) == 4  # 워밍업 1개 뒤부터 학습 300 + 검증 100씩
    assert all(f["test_trades"] > 0 for f in wf["folds"])
    assert wf["trades"] == sum(f["test_trades"] for f in wf["folds"])


def test_cli_backtest_csv(random_candles, tmp_path, capsys):
    path = tmp_path / "KRW-TEST_day.csv"
    random_candles.to_csv(path)
    code = main(["backtest", "--csv", str(path), "--param", "k=0.5", "--validate"])
    out = capsys.readouterr().out
    assert code in (0, 3)
    assert "기대값(거래당)" in out and "Profit Factor" in out and "판정:" in out and "워크포워드" in out


def test_cli_overrides(random_candles, tmp_path, capsys):
    path = tmp_path / "KRW-TEST_day.csv"
    random_candles.to_csv(path)
    main(["backtest", "--csv", str(path), "--fee-rate", "0", "--slippage", "0", "--no-risk"])
    assert "수수료 0% · 슬리피지 0%" in capsys.readouterr().out


def test_interval_override_scales_walk_forward():
    from tradebot.cli import _with_interval
    bot = load_config("config/bots.example.yaml").bot("BTC_MA")
    hourly = _with_interval(bot, "minute60")
    assert hourly.interval == "minute60"
    assert hourly.walk_forward["train_bars"] == 365 * 24 and hourly.walk_forward["test_bars"] == 90 * 24
    assert hourly.walk_forward["min_train_trades"] == 3 and hourly.params == bot.params


def test_trade_costs_recorded(random_candles):
    from tradebot.backtest import compute_metrics, run_backtest
    from tradebot.strategies import create_strategy
    res = run_backtest(random_candles, create_strategy("volatility_breakout"), 1_000_000,
                       CostModel(fee_rate=0.0005, slippage=0.001))
    m = compute_metrics(res)
    assert m["total_fees"] > 0 and m["total_slippage"] > 0
    t = res.trades[0]
    assert t.fees == pytest.approx(t.cost * 0.0005 + t.qty * t.exit_price * 0.0005)


def test_cli_risk_overrides_and_list(random_candles, tmp_path, capsys):
    path = tmp_path / "KRW-TEST_day.csv"
    random_candles.to_csv(path)
    main(["backtest", "--csv", str(path), "--trailing-stop", "10", "--position-pct", "50", "--stop-loss", "5"])
    out = capsys.readouterr().out
    assert "손절 5.0% · 추적손절 10.0%" in out and "투자비중 50%" in out
    main(["backtest", "--config", "config/bots.example.yaml", "--list-bots"])
    assert '"BTC_MA"' in capsys.readouterr().out


def test_walk_forward_trains_on_full_window(random_candles):
    """워밍업이 긴 전략도 학습 구간 전체(train_bars)를 평가한다."""
    from tradebot.backtest import walk_forward
    wf = walk_forward(random_candles, "ma_cross", {"long": [60, 120]}, 1_000_000, CostModel(), RiskRules(),
                      train_bars=300, test_bars=100, min_train_trades=1)
    first = wf["folds"][0]["test_start"]
    assert first == random_candles.index[120 + 300]


def test_max_warmup_covers_perturbations():
    from tradebot.backtest.validation import max_warmup
    assert max_warmup("rsi", {"period": 14}) == 17 * 20 + 1
    assert max_warmup("ma_cross", {}, grid={"long": [50, 150]}) == 150


def test_walk_forward_anchored_to_start(random_candles):
    from tradebot.backtest import walk_forward
    start = random_candles.index[200]
    wf = walk_forward(random_candles, "volatility_breakout", {"k": [0.5]}, 1_000_000, CostModel(), RiskRules(),
                      train_bars=300, test_bars=100, start=start)
    assert wf["folds"][0]["test_start"] == random_candles.index[500]


def test_perturbation_rounding_to_same_value_is_skipped():
    from tradebot.backtest.validation import perturbations
    assert perturbations({"hold_bars": 5}, 1.0) == []
    assert [k for k, _ in perturbations({"long": 60}, 20)] == ["long", "long"]


@pytest.mark.parametrize("risk", [
    {"position_pct": 300}, {"position_pct": 0}, {"stop_loss_pct": -5}, {"trailing_stop_pct": 100},
    {"take_profit_pct": 0}, {"daily_loss_pct": -1}, {"max_loss_pct": 120},
])
def test_invalid_risk_values_are_rejected(risk):
    with pytest.raises(ValueError):
        RiskRules(**risk)
