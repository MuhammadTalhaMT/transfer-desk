from backend.backtest.report import flag_columns


def test_flag_columns_keep_p_left_probability():
    cols = ["agent_left", "actual_left", "youngest_left", "agent_p_left", "actual_in_pool", "agent_q50"]
    assert flag_columns(cols) == ["agent_left", "actual_left", "youngest_left", "actual_in_pool"]
