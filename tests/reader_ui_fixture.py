"""为 test_reader_ui.cjs 生成纯合成响应。由独立 Python 进程调用，不启动服务。"""

import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def main():
    # 在 MVP 根目录运行，且必须在导入 app 及其他用例之前隔离数据目录。
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with TemporaryDirectory(prefix="folio-reader-") as tmp:
        os.environ["CASE_DATA"] = tmp
        import app
        from folio.reading import reading
        from tests.test_p1_ledger import make_payment_minefield_case

        if app.ROOT.resolve() != Path(tmp).resolve():
            raise RuntimeError("未能隔离测试数据目录")
        case = make_payment_minefield_case(with_mode_a=True)
        for doc in case["docs"]:
            doc["category"] = reading.group(doc["title"])
        # 第一条来源位于合同首页。第二页有独立文字，不能沿用首页的高亮坐标。
        contract = case["docs"][0]
        contract["pages"] = case["sources"][0]["pages"] = 2
        contract["refs"].append(["E01", 1])
        contract["text"].append("第二页合成条款")
        contract["spans"].append(dict(id="E01-S2", page=1, box=[0.1, 0.4, 0.6, 0.06],
                                      text=contract["text"][1], score=0.99))
        contract["page_records"].append(dict(page=1, status="parsed", reason="", span_count=1))

        folder = app.ROOT / case["id"]
        for doc in case["docs"]:
            (folder / doc["id"]).mkdir(parents=True)
        (folder / "case.json").write_text(json.dumps(case), encoding="utf-8")
        client = app.app.test_client()

        def get(suffix):
            response = client.get("/api/" + case["id"] + suffix)
            if response.status_code != 200:
                raise RuntimeError(f"合成数据请求失败 {suffix} ({response.status_code})")
            return response.get_json()

        json.dump({"sample": get(""), "issues": get("/issues")}, sys.stdout)


if __name__ == "__main__":
    main()
