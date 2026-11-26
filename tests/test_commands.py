from pa_agent.bot.commands import parse_command


def test_known_commands():
    assert parse_command("help").name == "help"
    assert parse_command("  Hi!  ").name == "help"
    assert parse_command("whoami").name == "whoami"
    c = parse_command("ping   extra  words")
    assert c.name == "ping" and c.args == "extra words"


def test_unknown_or_empty():
    assert parse_command("") is None
    assert parse_command(None) is None
    assert parse_command("I'll send the build by 5pm") is None
