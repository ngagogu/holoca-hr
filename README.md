# ホロカ ハイレア ビューア / hololive OCG High-Rarity Viewer

hololive OFFICIAL CARD GAME の公式カードリスト（日本語版・英語版）から、収録弾ごとのハイレア
（SEC / OUR / UR / HR / SY / SR / S）とプロモ（P）を一覧表示する非公式のファンツールです。

An unofficial fan tool that lists the high-rarity cards (SEC / OUR / UR / HR / SY / SR / S) and promos (P)
of each set from the official hololive OFFICIAL CARD GAME card lists (Japanese and English editions).

## 使い方 / How to use

`https://<アカウント名>.github.io/<リポジトリ名>/` を開きます。スマホではホーム画面に追加すると、アプリのように使えます。

- 右上の「EN / 日本語」ボタンで画面の言語を切り替え
- 「収録弾」で、カードの版（日本語版 / 英語版）と見たい弾を選ぶと、その弾のデータだけを読み込みます
- レアリティ・弾・名前で絞り込み、カードをタップすると拡大表示（左右スワイプで前後へ）
- 名前検索は ひらがな・カタカナ・ローマ字・英語名・カード番号 のどれでも可（例：kanata / かなた / Amane）
- プロモは、元になったカードの弾を拡大表示で確認できます

Open the page above (add it to your home screen on a phone).

- Switch the interface language with the "EN / 日本語" button
- Press "Sets" to choose the card edition (Japanese / English) and the sets to show
- Filter by rarity, set or name; tap a card to enlarge it (swipe left/right to browse)
- Search works with English names, Japanese (kana) names, romaji and card numbers
- For promos, the enlarged view shows which set the original card is from

## データの更新 / Data updates

GitHub Actions が毎週月曜 3:17（日本時間）に両方の公式サイトから取り直して公開し直します。
すぐに更新したいときは Actions →「カードデータを更新して公開」→「Run workflow」。

GitHub Actions refreshes both editions every Monday at 3:17 JST.
To refresh now: Actions → "カードデータを更新して公開" → "Run workflow".

## PC だけで使う（任意） / Run on a PC (optional)

```
python holoca_hr_viewer.py          # PC のブラウザで開く / open in this PC's browser
python holoca_hr_viewer.py --lan    # 同じ Wi-Fi のスマホからも開く / also open from a phone on the same Wi-Fi
```

## 注意 / Notes

- カード画像は保存・再配布せず、公式サイト上の画像を直接表示しています。
  Card images are not copied or redistributed; they are displayed directly from the official sites.
- カードの画像・名称などの権利は各権利者に帰属します。
  All card images and names belong to their respective rights holders.
