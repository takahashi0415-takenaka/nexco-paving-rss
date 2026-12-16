NEXCO西日本版 RSS 追加ファイル

このZIPには、既存の中日本版を残したまま西日本版を追加するためのファイルが入っています。

含まれるファイル:
- build_west.py
- test_build_west.py
- state_west.json
- .github/workflows/update.yml（既存workflowの置き換え用）
- docs/west.xml（初回実行時に自動生成される）

GitHubへの配置:
1. build_west.py と test_build_west.py をリポジトリ直下へ追加
2. state_west.json をリポジトリ直下へ追加
3. .github/workflows/update.yml で既存の同名workflowを置き換え
4. 既存の build.py、test_build.py、state.json は変更・削除しない
5. GitHub Actionsを手動実行してテストとRSS生成を確認

公開URL:
https://takahashi0415-takenaka.github.io/nexco-paving-rss/west.xml

注意:
- 公式RSS一覧のリンク先で確認した10本を設定しています。
- 10本のRSS取得のうち1本でも失敗した場合は、取りこぼしを避けるためworkflowを失敗させます。
- 公告日が当日の案件だけをwest.xmlへ掲載します。
- 訂正・変更・取消・質問回答等のタイトル/説明は除外します。
- RSS自体が「舗装工事」分類なので、中日本版のようなタイトル内「舗装」語句チェックは追加していません。
