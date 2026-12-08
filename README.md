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
- プロモは、拡大表示で「元のカードの弾」と「配布元（PRパック・大会賞品など）」を確認できます

Open the page above (add it to your home screen on a phone).

- Switch the interface language with the "EN / 日本語" button
- Press "Sets" to choose the card edition (Japanese / English) and the sets to show
- Filter by rarity, set or name; tap a card to enlarge it (swipe left/right to browse)
- Search works with English names, Japanese (kana) names, romaji and card numbers
- For promos, the enlarged view shows the original card's set and where the promo was distributed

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

## プロモの配布元 / Promo distribution sources

- 公式サイトのニュース・イベント・商品ページに載ったプロモ（画像名にカード番号と `_P` があるもの）を毎週自動で記録します。
  毎月書き換わるショップ大会・交流会のページも毎週記録するので、新しいPRパックは順にたまっていきます。
- 公式サイトに残っていない過去の分は `promo_sources_manual.csv` に手で追記できます（GitHub上で編集→保存すると自動で反映）。

```
edition,card_no,source,url,memo
ja,hBP01-012,ベーシックPRパック vol.1,https://x.com/hololive_OCG/status/...,公式Xの告知
```

- edition：ja（日本語版）/ en（英語版）　card_no：カード番号　source：配布元　url：根拠のURL　memo：補足

The official news/event/product pages are checked weekly; older promos can be added by hand to `promo_sources_manual.csv`.

## 注意 / Notes

- カード画像は保存・再配布せず、公式サイト上の画像を直接表示しています。
  Card images are not copied or redistributed; they are displayed directly from the official sites.
- カードの画像・名称などの権利は各権利者に帰属します。
  All card images and names belong to their respective rights holders.
