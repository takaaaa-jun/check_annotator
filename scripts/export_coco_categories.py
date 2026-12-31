"""登録済みMySQLカテゴリをCOCOへ渡す。MySQL・COCOのIDは同一視しない。"""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from sqlalchemy import create_engine
from app.services.category_export import export_blueprint


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-code', default='original-food-256-v1')
    parser.add_argument('--dataset-id', type=int, required=True)
    parser.add_argument('--dataset-name', default='food_detection')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    from app.database import build_database_url, build_engine_options
    from sqlalchemy.engine import make_url
    url = make_url(build_database_url())
    if url.drivername != 'mysql+pymysql' or url.database != 'check_annotator':
        raise ValueError('MySQLのcheck_annotator DBを指定してください。')
    engine = create_engine(url, **build_engine_options(str(url)))
    try:
        # 一貫したスナップショットから読み出し、DBへの書き込みは行わない。
        with engine.connect().execution_options(isolation_level='REPEATABLE READ') as connection:
            with connection.begin():
                data = export_blueprint(connection, args.source_code, args.dataset_id, args.dataset_name)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
        print(json.dumps({'sourceCategories': len(data['sourceCategories']), 'targetCategories': len(data['targetCategories']),
                          'mappings': len(data['mappings']), 'datasetId': data['datasetId']}, ensure_ascii=False))
    finally:
        engine.dispose()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(str(error) if isinstance(error, ValueError) else type(error).__name__, file=sys.stderr)
        sys.exit(1)
