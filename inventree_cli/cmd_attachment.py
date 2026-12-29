"""Attachments by pk, whatever record they are on."""

from pathlib import Path

from . import CliError, validate
from .output import no_change, printable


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
    out = validate.download_name(att, a.output)
    if a.output is None and out.is_file() and validate.already_saved(att, out.stat().st_size):
        return no_change(f"{out} is attachment {a.pk} already (same name and size; the content "
                         "was not compared)")
    out = validate.check_download(att, a.output)
    validate.check_output(str(out), a.output is not None, False, False, out.parent.is_dir())
    print(printable(f"attachment {a.pk} on {att.get('model_type')} {att.get('model_id')}: "
                    f"{att.get('filename')} -> {out}"))
    if not c.apply:
        print("dry run; re-run with --apply to write the file")
        return
    c.download(att["attachment"], Path(out))
    print(printable(f"wrote {out}"))


def run(c, a):
    VERBS[a.verb](c, a)


VERBS = {"get": get}
