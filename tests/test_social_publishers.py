"""Tests for the 12-platform social media publisher engine & calendar execution semantics."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from moltskin.services.core import social_publishers


ALL_12_PLATFORMS = (
    "TikTok",
    "X",
    "Instagram",
    "YouTube",
    "Xiaohongshu",
    "Douyin",
    "Bilibili",
    "Threads",
    "Reddit",
    "LinkedIn",
    "Facebook",
    "Pinterest",
)


def test_all_12_platforms_have_studio_and_home_urls():
    for plat in ALL_12_PLATFORMS:
        assert plat in social_publishers.PLATFORM_STUDIO_URLS
        assert plat in social_publishers.PLATFORM_HOME_URLS
        assert plat in social_publishers.PLATFORM_MANAGE_POSTS_URLS
        assert social_publishers.PLATFORM_STUDIO_URLS[plat].startswith("https://")
        assert social_publishers.PLATFORM_MANAGE_POSTS_URLS[plat].startswith("https://")


def test_platform_aliases_resolve_cleanly():
    assert social_publishers.normalize_platform("小红书") == "Xiaohongshu"
    assert social_publishers.normalize_platform("xhs") == "Xiaohongshu"
    assert social_publishers.normalize_platform("抖音") == "Douyin"
    assert social_publishers.normalize_platform("B站") == "Bilibili"
    assert social_publishers.normalize_platform("twitter") == "X"
    assert social_publishers.normalize_platform("ig") == "Instagram"
    assert social_publishers.normalize_platform("yt") == "YouTube"


@pytest.mark.parametrize("platform", ALL_12_PLATFORMS)
def test_auto_publish_flow_all_12_platforms(platform: str, tmp_path: Path):
    filled_texts: list[str] = []
    long_body = "Moltskin multi-platform post test " + ("A" * 900)
    demo_media = tmp_path / "demo.mp4"
    demo_media.write_bytes(b"\x00\x00\x00\x18ftypmp42")

    with (
        patch.object(social_publishers.cdp, "navigate") as mock_nav,
        patch.object(social_publishers, "_check_login_required", return_value=False),
        patch.object(social_publishers, "_detect_post_publish_blocker", return_value=(False, "")),
        patch.object(social_publishers, "_wait_any_selector", return_value="input[type='file']"),
        patch.object(social_publishers.cdp, "set_file_input") as mock_upload,
        patch.object(social_publishers.cdp, "fill", side_effect=lambda _d, _s, v, **_kw: filled_texts.append(v)),
        patch.object(social_publishers, "_click_first", return_value=True),
        patch.object(social_publishers.time, "sleep"),
    ):
        res = social_publishers.publish_to_platform(
            tmp_path,
            platform=platform,
            title="Launch Title",
            body=long_body,
            local_files=[str(demo_media)],
            publish_mode="auto",
        )

    assert mock_nav.called
    assert mock_upload.called
    assert res.login_required is False
    assert res.uploaded_count == 1
    assert res.published is True
    assert "已点击发布" in res.summary
    # Verify no 500-char truncation on platforms that allow > 500 chars
    if platform not in ("Threads", "Pinterest"):
        assert any(len(t) > 500 for t in filled_texts)


@pytest.mark.parametrize("platform", ["今日头条", "头条号", "头条", "toutiao", "Toutiao"])
def test_toutiao_creator_urls_and_aliases(platform: str):
    from moltskin.services.core import social_accounts

    assert social_accounts.normalize_platform(platform) == "toutiao"
    assert social_publishers.normalize_platform(platform) == "Toutiao"
    studio = social_publishers.PLATFORM_STUDIO_URLS["Toutiao"]
    assert social_accounts.match_platform_for_url(studio) == "toutiao"
    assert studio.endswith("/graphic/publish")
    assert social_publishers.PLATFORM_MANAGE_POSTS_URLS["Toutiao"].endswith("/manage/content/all")


@pytest.mark.parametrize("mode", ["draft", "auto"])
def test_toutiao_prepares_full_article_without_submitting(tmp_path: Path, mode: str):
    body = "第一段\n" + "文" * 4100 + "末段"
    with (
        patch.object(social_publishers.cdp, "navigate", return_value={"target_id": "article"}) as nav,
        patch.object(social_publishers, "_check_login_required", return_value=False),
        patch.object(social_publishers.cdp, "wait_for"),
        patch.object(social_publishers.cdp, "evaluate", side_effect=[
            {"result": ["", ""]}, {"result": ["标题", ""]}, {"result": ["标题", body.replace("\n", "")]},
        ]),
        patch.object(social_publishers.cdp, "fill") as fill,
        patch.object(social_publishers, "_click_first") as click,
        patch.object(social_publishers.time, "sleep"),
    ):
        result = social_publishers.publish_to_platform(
            tmp_path, platform="头条号", title="标题", body=body, publish_mode=mode,
        )
    assert nav.call_args.args[1] == "https://mp.toutiao.com/profile_v4/graphic/publish"
    assert [c.args[2] for c in fill.call_args_list] == ["标题", body]
    assert all(c.kwargs["target_id"] == "article" and not c.kwargs["clear"] for c in fill.call_args_list)
    assert result.title_filled and result.body_filled
    assert not result.submitted and not result.published
    click.assert_not_called()


@pytest.mark.parametrize("states, writes", [
    ([None], 0),
    ([["", "已有草稿"]], 0),
    ([["", ""], ["不匹配", ""]], 1),
    ([["", ""], ["标题", ""], ["标题", "部分"]], 2),
])
def test_toutiao_stops_on_editor_mismatch(tmp_path: Path, states, writes):
    result = social_publishers.PublishResult("Toutiao", "https://mp.toutiao.com/")
    with (
        patch.object(social_publishers.cdp, "wait_for"),
        patch.object(social_publishers.cdp, "evaluate", side_effect=states),
        patch.object(social_publishers.cdp, "fill") as fill,
        patch.object(social_publishers, "_submit_once") as submit,
    ):
        social_publishers._publish_toutiao(
            tmp_path, result, title="标题", body="完整正文", files=[], target_id="article",
        )
    assert result.warning and not result.body_filled
    assert fill.call_count == writes
    submit.assert_not_called()


def test_toutiao_does_not_silently_drop_media_or_edit_a_custom_url(tmp_path: Path):
    with patch.object(social_publishers.cdp, "navigate") as nav:
        result = social_publishers.publish_to_platform(
            tmp_path, platform="Toutiao", title="标题", body="正文", target_url="https://example.invalid/",
        )
        assert result.warning
        nav.assert_not_called()
    result = social_publishers.PublishResult("Toutiao", "https://mp.toutiao.com/")
    social_publishers._publish_toutiao(
        tmp_path, result, title="标题", body="正文", files=["image.png"], target_id="article",
    )
    assert result.warning and not result.body_filled


def test_draft_mode_never_clicks_publish(tmp_path: Path):
    with (
        patch.object(social_publishers.cdp, "navigate"),
        patch.object(social_publishers, "_check_login_required", return_value=False),
        patch.object(social_publishers, "_wait_any_selector", return_value="[data-testid='tweetTextarea_0']"),
        patch.object(social_publishers.cdp, "fill"),
        patch.object(social_publishers, "_click_first") as mock_click,
        patch.object(social_publishers.time, "sleep"),
    ):
        res = social_publishers.publish_to_platform(
            tmp_path,
            platform="X",
            title="Draft only",
            body="Do not publish yet",
            publish_mode="draft",
        )

    assert res.published is False
    assert res.body_filled is True
    assert not mock_click.called
    assert "草稿模式" in res.summary


def test_login_wall_short_circuits_cleanly(tmp_path: Path):
    with (
        patch.object(social_publishers.cdp, "navigate"),
        patch.object(social_publishers, "_check_login_required", return_value=True),
        patch.object(social_publishers.cdp, "fill") as mock_fill,
        patch.object(social_publishers.time, "sleep"),
    ):
        res = social_publishers.publish_to_platform(
            tmp_path,
            platform="TikTok",
            title="Test",
            body="Body",
            publish_mode="auto",
        )

    assert res.login_required is True
    assert res.published is False
    assert not mock_fill.called
    assert "登录态已失效" in res.summary


def test_missing_media_and_blank_post_guards(tmp_path: Path):
    with patch.object(social_publishers.cdp, "navigate") as mock_nav:
        missing_res = social_publishers.publish_to_platform(
            tmp_path,
            platform="Xiaohongshu",
            title="Title",
            body="Body",
            local_files=[str(tmp_path / "deleted_video.mp4")],
            publish_mode="auto",
        )
        blank_res = social_publishers.publish_to_platform(
            tmp_path,
            platform="X",
            title="   ",
            body="",
            local_files=[],
            publish_mode="auto",
        )

    assert not mock_nav.called
    assert missing_res.published is False
    assert "素材文件不存在" in missing_res.warning
    assert blank_res.published is False
    assert "为空" in blank_res.warning


def test_post_publish_captcha_blocker_downgrades_published_flag(tmp_path: Path):
    with (
        patch.object(social_publishers.cdp, "navigate"),
        patch.object(social_publishers, "_check_login_required", return_value=False),
        patch.object(social_publishers, "_wait_any_selector", return_value="[data-testid='tweetTextarea_0']"),
        patch.object(social_publishers.cdp, "fill"),
        patch.object(social_publishers, "_click_first", return_value=True),
        patch.object(social_publishers, "_detect_post_publish_blocker", return_value=(True, "检测到验证码弹窗")),
        patch.object(social_publishers.time, "sleep"),
    ):
        res = social_publishers.publish_to_platform(
            tmp_path,
            platform="X",
            title="",
            body="Hello world",
            publish_mode="auto",
        )

    assert res.captcha_blocked is True
    assert res.published is False
    assert "人机验证" in res.summary
