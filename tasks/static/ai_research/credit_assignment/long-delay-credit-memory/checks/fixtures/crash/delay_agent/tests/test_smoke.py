def test_import():
    import delay_agent
    assert callable(delay_agent.train)
