"""Attachments by pk, whatever record they are on."""

from pathlib import Path

from . import CliError, validate


def register(sub, common):
    p = sub.add_parser("attachment", help="attached files")
    s = p.add_subparsers(dest="verb", required=True)
    x = s.add_parser("get", parents=[common],
                     help="save an attached file locally (--apply writes it)")
    x.add_argument("pk", type=int, help="as listed by `<noun> attachments`")
    x.add_argument("-o", "--output", help="default: the attachment's filename, here")
    return s


def get(c, a):
    att = c.get_or_none(f"attachment/{a.pk}/")
    if att is None:
        raise CliError(f"attachment pk {a.pk} not found")
    out = validate.check_download(att, a.output)
    print(f"attachment {a.pk} on {att.get('model_type')} {att.get('model_id')}: "
          f"{att.get('filename')} -> {out}")
    if not c.apply:
        print("dry run; re-run with --apply to write the file")
        return
    c.download(att["attachment"], Path(out))
    print(f"wrote {out}")


def run(c, a):
    VERBS[a.verb](c, a)


VERBS = {"get": get}
