from codespringhub.core import user_space


def test_first_use_creates_everything_once(cfg, isolated):
    first = user_space.ensure(cfg, "alice")
    assert first.created == [
        "~/CodeSpring",
        "~/CodeSpring/docs",
        "~/.codespring",
        "BSR space",
        "~/CodeSpring/context.md",
    ]
    assert first.visible == isolated["home"] / "CodeSpring"
    assert first.context_page.read_text().startswith("---\ntitle: My context")
    assert user_space.ensure(cfg, "alice").created == []


def test_existing_files_are_never_changed(cfg, isolated):
    page = isolated["home"] / "CodeSpring" / "context.md"
    page.parent.mkdir(parents=True)
    page.write_text("mine")
    space = user_space.ensure(cfg, "alice")
    assert page.read_text() == "mine"
    assert "~/CodeSpring/context.md" not in space.created
    assert "~/CodeSpring" not in space.created


def test_private_modes(cfg):
    space = user_space.ensure(cfg, "alice")
    assert space.visible.stat().st_mode & 0o077 == 0
    assert space.context_page.stat().st_mode & 0o077 == 0
    assert space.bsr.stat().st_mode & 0o007 == 0
