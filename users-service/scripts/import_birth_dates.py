"""Apply only a reviewed DOB plan. Default is a strictly read-only dry run.

Use --apply only after deployment, independent review and a confirmed DB backup.
No account, messenger binding, enrollment, preference, status or contact is written.
"""
from pathlib import Path
import argparse, asyncio, json
from src.config import get_settings
from src.core.database import Database
from src.services.birthday_import import apply_plan


async def run(args):
    plan=json.loads(Path(args.plan).read_text(encoding='utf-8'))
    if args.apply and (args.expected_source_sha256 != plan['source_sha256'] or not args.backup_evidence):
        raise ValueError('Apply requires exact source SHA and a verified backup evidence path')
    if args.apply and not Path(args.backup_evidence).is_file():
        raise ValueError('Backup evidence must exist before apply')
    db=Database(get_settings().database_url)
    try:
        async with db.session_factory() as session:
            async with session.begin():
                if not args.apply and session.get_bind().dialect.name == 'postgresql':
                    from sqlalchemy import text
                    await session.execute(text('SET TRANSACTION READ ONLY'))
                result=await apply_plan(session,plan,dry_run=not args.apply)
                print(json.dumps({**result,'committed':args.apply,'source_sha256':plan['source_sha256']}))
    finally:
        await db.dispose()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--plan',required=True)
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--expected-source-sha256')
    parser.add_argument('--backup-evidence')
    asyncio.run(run(parser.parse_args()))
