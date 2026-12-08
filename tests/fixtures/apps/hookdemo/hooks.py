"""A fixture app exercising every hook."""

from __future__ import annotations

TIMEOUTS = {"configure": 5000}


def harvest(ctx):
    return ctx.secrets.get("api_key").reveal()


def pre_install(ctx):
    ctx.progress("pre_install")


def health(ctx):
    return True


def post_install(ctx):
    ctx.activity.log("post_install", {"app": ctx.app.id})


def configure(ctx):
    return None


def on_cert_renew(ctx, cert):
    return cert


def adopt(ctx, v1):
    return v1


def login_check(ctx):
    return True


def link_arr_tv(ctx, provider):
    return provider


def unlink_arr_tv(ctx, provider):
    return provider


def link_torrent_client(ctx, provider):
    return provider


def unlink_torrent_client(ctx, provider):
    return provider
