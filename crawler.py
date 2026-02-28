"""
内部統制評価報告書 PDFクローラー

総務省の内部統制制度ページ（https://www.soumu.go.jp/main_sosiki/jichi_gyousei/bunken/naibu_tousei.html）
から各自治体のリンクを辿り、内部統制評価報告書のPDFを収集する。

使い方:
    pip install requests beautifulsoup4 lxml
    python crawler.py

出力:
    output/pdfs/          ... 全PDFファイル（累積）
    output/pdfs/New/      ... 今回の実行で新たに取得したPDFのみ（毎回リセット）
    output/metadata.csv   ... PDF名・元URL・取得日の一覧
    output/crawler.log    ... 実行ログ
"""

from __future__ import annotations

import csv
import logging
import os
import re
import shutil
import time
from datetime import datetime
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

# -------------------------------------------------------
# 設定
# -------------------------------------------------------
BASE_URL = "https://www.soumu.go.jp/main_sosiki/jichi_gyousei/bunken/naibu_tousei.html"

# 出力ディレクトリ
OUTPUT_DIR = "output"
PDF_DIR = os.path.join(OUTPUT_DIR, "pdfs")       # 全PDF（累積）
NEW_DIR = os.path.join(PDF_DIR, "New")            # 今回新たに取得したPDFのみ（毎回リセット）
METADATA_CSV = os.path.join(OUTPUT_DIR, "metadata.csv")
LOG_FILE = os.path.join(OUTPUT_DIR, "crawler.log")

# リクエスト間隔（秒）— サーバー負荷軽減のため
REQUEST_INTERVAL = 2.0

# タイムアウト（秒）
TIMEOUT = 30

# ブラウザに見せかけるHTTPヘッダー
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ja,en-US;q=0.7,en;q=0.3",
}

# 内部統制評価報告書に関連するキーワード（PDF URLや文言のマッチング用）
REPORT_KEYWORDS = [
    "内部統制評価報告書",
    "内部統制",
    "審査意見書",
    "naibu_tousei",
    "naibutousei",
    "internal_control",
]

# URLドメインの部分文字列から自治体名（日本語）への対応表
# 長いパターンが優先されるよう url_to_muni_name() 内で降順ソートして照合する
_URL_MUNI_MAP: dict[str, str] = {
    # ===== 都道府県 =====
    "pref.hokkaido":  "北海道",
    "hokkaido.lg.jp": "北海道",
    "pref.aomori":    "青森県",
    "pref.iwate":     "岩手県",
    "pref.miyagi":    "宮城県",
    "pref.akita":     "秋田県",
    "pref.yamagata":  "山形県",
    "pref.fukushima": "福島県",
    "pref.ibaraki":   "茨城県",
    "pref.tochigi":   "栃木県",
    "pref.gunma":     "群馬県",
    "pref.saitama":   "埼玉県",
    "pref.chiba":     "千葉県",
    "metro.tokyo":    "東京都",
    "pref.tokyo":     "東京都",
    "pref.kanagawa":  "神奈川県",
    "pref.niigata":   "新潟県",
    "pref.toyama":    "富山県",
    "pref.ishikawa":  "石川県",
    "pref.fukui":     "福井県",
    "pref.yamanashi": "山梨県",
    "pref.nagano":    "長野県",
    "pref.gifu":      "岐阜県",
    "pref.shizuoka":  "静岡県",
    "pref.aichi":     "愛知県",
    "pref.mie":       "三重県",
    "pref.shiga":     "滋賀県",
    "pref.kyoto":     "京都府",
    "pref.osaka":     "大阪府",
    "pref.hyogo":     "兵庫県",
    "pref.nara":      "奈良県",
    "pref.wakayama":  "和歌山県",
    "pref.tottori":   "鳥取県",
    "pref.shimane":   "島根県",
    "pref.okayama":   "岡山県",
    "pref.hiroshima": "広島県",
    "pref.yamaguchi": "山口県",
    "pref.tokushima": "徳島県",
    "pref.kagawa":    "香川県",
    "pref.ehime":     "愛媛県",
    "pref.kochi":     "高知県",
    "pref.fukuoka":   "福岡県",
    "pref.saga":      "佐賀県",
    "pref.nagasaki":  "長崎県",
    "pref.kumamoto":  "熊本県",
    "pref.oita":      "大分県",
    "pref.miyazaki":  "宮崎県",
    "pref.kagoshima": "鹿児島県",
    "pref.okinawa":   "沖縄県",
    # ===== 政令指定都市 =====
    "city.sapporo":    "北海道札幌市",
    "city.sendai":     "宮城県仙台市",
    "city.saitama":    "埼玉県さいたま市",
    "city.chiba":      "千葉県千葉市",
    "city.yokohama":   "神奈川県横浜市",
    "city.kawasaki":   "神奈川県川崎市",
    "city.sagamihara": "神奈川県相模原市",
    "city.niigata":    "新潟県新潟市",
    "city.shizuoka":   "静岡県静岡市",
    "city.hamamatsu":  "静岡県浜松市",
    "city.nagoya":     "愛知県名古屋市",
    "city.kyoto":      "京都府京都市",
    "city.osaka":      "大阪府大阪市",
    "city.sakai":      "大阪府堺市",
    "city.kobe":       "兵庫県神戸市",
    "city.okayama":    "岡山県岡山市",
    "city.hiroshima":  "広島県広島市",
    "city.kitakyushu": "福岡県北九州市",
    "city.fukuoka":    "福岡県福岡市",
    "city.kumamoto":   "熊本県熊本市",
    # ===== 中核市・その他主要都市 =====
    "city.asahikawa":     "北海道旭川市",
    "city.hakodate":      "北海道函館市",
    "city.obihiro":       "北海道帯広市",
    "city.kushiro":       "北海道釧路市",
    "city.kitami":        "北海道北見市",
    "city.tomakomai":     "北海道苫小牧市",
    "city.morioka":       "岩手県盛岡市",
    "city.akita":         "秋田県秋田市",
    "city.yamagata":      "山形県山形市",
    "city.fukushima":     "福島県福島市",
    "city.koriyama":      "福島県郡山市",
    "city.iwaki":         "福島県いわき市",
    "city.mito":          "茨城県水戸市",
    "city.tsukuba":       "茨城県つくば市",
    "city.utsunomiya":    "栃木県宇都宮市",
    "city.maebashi":      "群馬県前橋市",
    "city.takasaki":      "群馬県高崎市",
    "city.kawagoe":       "埼玉県川越市",
    "city.tokorozawa":    "埼玉県所沢市",
    "city.funabashi":     "千葉県船橋市",
    "city.matsudo":       "千葉県松戸市",
    "city.kashiwa":       "千葉県柏市",
    "city.ichikawa":      "千葉県市川市",
    "city.hachioji":      "東京都八王子市",
    "city.toyama":        "富山県富山市",
    "city.kanazawa":      "石川県金沢市",
    "city.fukui":         "福井県福井市",
    "city.kofu":          "山梨県甲府市",
    "city.nagano":        "長野県長野市",
    "city.matsumoto":     "長野県松本市",
    "city.gifu":          "岐阜県岐阜市",
    "city.toyohashi":     "愛知県豊橋市",
    "city.okazaki":       "愛知県岡崎市",
    "city.ichinomiya":    "愛知県一宮市",
    "city.toyota":        "愛知県豊田市",
    "city.tsu":           "三重県津市",
    "city.yokkaichi":     "三重県四日市市",
    "city.otsu":          "滋賀県大津市",
    "city.toyonaka":      "大阪府豊中市",
    "city.higashiosaka":  "大阪府東大阪市",
    "city.suita":         "大阪府吹田市",
    "city.takatsuki":     "大阪府高槻市",
    "city.hirakata":      "大阪府枚方市",
    "city.amagasaki":     "兵庫県尼崎市",
    "city.himeji":        "兵庫県姫路市",
    "city.akashi":        "兵庫県明石市",
    "city.nishinomiya":   "兵庫県西宮市",
    "city.nara":          "奈良県奈良市",
    "city.wakayama":      "和歌山県和歌山市",
    "city.tottori":       "鳥取県鳥取市",
    "city.yonago":        "鳥取県米子市",
    "city.matsue":        "島根県松江市",
    "city.kurashiki":     "岡山県倉敷市",
    "city.fukuyama":      "広島県福山市",
    "city.kure":          "広島県呉市",
    "city.shimonoseki":   "山口県下関市",
    "city.tokushima":     "徳島県徳島市",
    "city.takamatsu":     "香川県高松市",
    "city.matsuyama":     "愛媛県松山市",
    "city.kochi":         "高知県高知市",
    "city.kurume":        "福岡県久留米市",
    "city.nagasaki":      "長崎県長崎市",
    "city.sasebo":        "長崎県佐世保市",
    "city.goto":          "長崎県五島市",
    "city.oita":          "大分県大分市",
    "city.miyazaki":      "宮崎県宮崎市",
    "city.kagoshima":     "鹿児島県鹿児島市",
    "city.naha":          "沖縄県那覇市",
    # ===== 東京都特別区（23区）=====
    # 各区の実際のドメインを確認して追加
    "city.chiyoda.lg":          "東京都千代田区",   # city.chiyoda.lg.jp
    "city.chuo.lg":             "東京都中央区",     # city.chuo.lg.jp
    "city.minato.tokyo":        "東京都港区",       # city.minato.tokyo.jp
    "city.shinjuku.lg":         "東京都新宿区",     # city.shinjuku.lg.jp
    "city.bunkyo.lg":           "東京都文京区",     # city.bunkyo.lg.jp
    "city.taito.lg":            "東京都台東区",     # city.taito.lg.jp
    "city.sumida.lg":           "東京都墨田区",     # city.sumida.lg.jp
    "city.koto.lg":             "東京都江東区",     # city.koto.lg.jp
    "city.shinagawa.tokyo":     "東京都品川区",     # city.shinagawa.tokyo.jp
    "city.meguro.tokyo":        "東京都目黒区",     # city.meguro.tokyo.jp
    "city.ota.tokyo":           "東京都大田区",     # city.ota.tokyo.jp（群馬県太田市と区別）
    "city.setagaya.lg":         "東京都世田谷区",   # city.setagaya.lg.jp
    "city.shibuya.tokyo":       "東京都渋谷区",     # city.shibuya.tokyo.jp
    "tokyo-nakano.lg":          "東京都中野区",     # city.tokyo-nakano.lg.jp（中野という名前が他自治体と重複するため）
    "city.suginami.tokyo":      "東京都杉並区",     # city.suginami.tokyo.jp
    "city.toshima.lg":          "東京都豊島区",     # city.toshima.lg.jp
    "city.kita.lg":             "東京都北区",       # city.kita.lg.jp
    "city.arakawa.tokyo":       "東京都荒川区",     # city.arakawa.tokyo.jp
    "city.itabashi.tokyo":      "東京都板橋区",     # city.itabashi.tokyo.jp
    "city.nerima.tokyo":        "東京都練馬区",     # city.nerima.tokyo.jp
    "city.adachi.tokyo":        "東京都足立区",     # city.adachi.tokyo.jp
    "city.katsushika.lg":       "東京都葛飾区",     # city.katsushika.lg.jp
    "city.edogawa.tokyo":       "東京都江戸川区",   # city.edogawa.tokyo.jp
    # 上記より短い代替パターン（長いパターンが存在しない場合のフォールバック）
    "city.adachi":              "東京都足立区",     # city.adachi.tokyo より短い→後で照合
    "city.taito":               "東京都台東区",     # city.taito.lg より短い→後で照合
    "city.minato":              "東京都港区",       # city.minato.tokyo より短い→後で照合
    "city.suginami":            "東京都杉並区",     # city.suginami.tokyo より短い→後で照合
    # ===== 東京都の市（八王子市は既存）=====
    # 部分文字列の誤照合を防ぐため、長い名前を短い名前より前のキーとして辞書に定義
    # （url_to_muni_name 内で降順ソートして照合するため）
    "city.higashimurayama":     "東京都東村山市",
    "city.higashikurume":       "東京都東久留米市",
    "city.higashiyamato":       "東京都東大和市",
    "city.musashimurayama":     "東京都武蔵村山市",
    "city.musashino":           "東京都武蔵野市",
    "city.fuchu.tokyo":         "東京都府中市",     # 広島県府中市（city.fuchu.hiroshima）と区別
    "city.tachikawa":           "東京都立川市",
    "city.mitaka":              "東京都三鷹市",
    "city.ome":                 "東京都青梅市",
    "city.akishima":            "東京都昭島市",
    "city.chofu":               "東京都調布市",
    "city.machida":             "東京都町田市",
    "city.koganei":             "東京都小金井市",
    "city.kodaira":             "東京都小平市",
    "city.hino":                "東京都日野市",
    "city.kokubunji":           "東京都国分寺市",
    "city.kunitachi":           "東京都国立市",
    "city.fussa":               "東京都福生市",
    "city.komae":               "東京都狛江市",
    "city.kiyose":              "東京都清瀬市",
    "city.tama":                "東京都多摩市",
    "city.inagi":               "東京都稲城市",
    "city.hamura":              "東京都羽村市",
    "city.akiruno":             "東京都あきる野市",
    "city.nishitokyo":          "東京都西東京市",
    # ===== 北海道（追加）=====
    "city.kitahiroshima":       "北海道北広島市",   # city.hiroshima より長い→先に照合
    "city.otaru":               "北海道小樽市",
    "city.muroran":             "北海道室蘭市",
    "city.iwamizawa":           "北海道岩見沢市",
    "city.ebetsu":              "北海道江別市",
    "city.chitose":             "北海道千歳市",
    "city.eniwa":               "北海道恵庭市",
    # ===== 青森県 =====
    "city.aomori.aomori":       "青森県青森市",     # city.aomori.aomori.jp（旧地域型ドメイン）
    "city.hachinohe.aomori":    "青森県八戸市",     # city.hachinohe.aomori.jp（旧地域型ドメイン）
    "city.hirosaki":            "青森県弘前市",
    "city.mutsu":               "青森県むつ市",
    "city.misawa":              "青森県三沢市",
    "city.goshogawara":         "青森県五所川原市",
    "city.towada":              "青森県十和田市",
    # ===== 岩手県 =====
    "city.hanamaki":            "岩手県花巻市",
    "city.ichinoseki":          "岩手県一関市",
    "city.oshu":                "岩手県奥州市",
    "city.kitakami":            "岩手県北上市",
    "city.miyako":              "岩手県宮古市",     # 沖縄県宮古島市（city.miyakojima）より短い→後で照合
    # ===== 宮城県 =====
    "city.ishinomaki":          "宮城県石巻市",
    "city.osaki.miyagi":        "宮城県大崎市",
    "city.tagajo":              "宮城県多賀城市",
    "city.tome":                "宮城県登米市",
    "city.kesennuma":           "宮城県気仙沼市",
    # ===== 秋田県（追加）=====
    "city.yokote":              "秋田県横手市",
    "city.daisen":              "秋田県大仙市",
    "city.odate":               "秋田県大館市",
    # ===== 山形県（追加）=====
    "city.yonezawa":            "山形県米沢市",
    "city.tsuruoka":            "山形県鶴岡市",
    "city.sakata":              "山形県酒田市",
    "city.tendo":               "山形県天童市",
    "city.higashine":           "山形県東根市",
    # ===== 茨城県（追加）=====
    "city.hitachinaka":         "茨城県ひたちなか市",  # city.hitachi より長い→先に照合
    "city.hitachi":             "茨城県日立市",
    "city.tsuchiura":           "茨城県土浦市",
    "city.koga":                "茨城県古河市",
    # ===== 栃木県（追加）=====
    "city.nasushiobara":        "栃木県那須塩原市",
    "city.tochigi.tochigi":     "栃木県栃木市",     # pref.tochigi（栃木県）と区別
    "city.ashikaga":            "栃木県足利市",
    "city.oyama":               "栃木県小山市",
    "city.nikko":               "栃木県日光市",
    # ===== 群馬県（追加）=====
    "city.isesaki":             "群馬県伊勢崎市",   # city.ise（三重県伊勢市）より長い→先に照合
    "city.kiryu":               "群馬県桐生市",
    "city.ota.gunma":           "群馬県太田市",     # 東京都大田区（city.ota.tokyo）と区別
    "city.numata":              "群馬県沼田市",
    "city.tatebayashi":         "群馬県館林市",
    # ===== 埼玉県（追加）=====
    "city.kumagaya":            "埼玉県熊谷市",
    "city.koshigaya":           "埼玉県越谷市",
    "city.fujimi":              "埼玉県富士見市",   # city.fuji（静岡県富士市）より長い→先に照合
    "city.kasukabe":            "埼玉県春日部市",
    "city.soka":                "埼玉県草加市",
    "city.ageo":                "埼玉県上尾市",
    "city.niiza":               "埼玉県新座市",
    "city.iruma":               "埼玉県入間市",
    "city.kuki":                "埼玉県久喜市",
    # ===== 千葉県（追加）=====
    "city.nagareyama":          "千葉県流山市",
    "city.narashino":           "千葉県習志野市",
    "city.narita":              "千葉県成田市",
    "city.yachiyo":             "千葉県八千代市",
    "city.ichihara":            "千葉県市原市",
    "city.choshi":              "千葉県銚子市",
    "city.yotukaido":           "千葉県四街道市",
    "city.kisarazu":            "千葉県木更津市",
    # ===== 神奈川県（追加）=====
    "city.yokosuka":            "神奈川県横須賀市",
    "city.hiratsuka":           "神奈川県平塚市",
    "city.fujisawa":            "神奈川県藤沢市",
    "city.chigasaki":           "神奈川県茅ヶ崎市",
    "city.odawara":             "神奈川県小田原市",
    "city.atsugi":              "神奈川県厚木市",
    "city.yamato":              "神奈川県大和市",   # 大和高田市（city.yamatotakada）より短い→後で照合
    "city.ebina":               "神奈川県海老名市",
    "city.hadano":              "神奈川県秦野市",
    "city.zama":                "神奈川県座間市",
    # ===== 新潟県（追加）=====
    "city.nagaoka":             "新潟県長岡市",     # 長岡京市（city.nagaokakyo）より短い→後で照合
    "city.sanjo":               "新潟県三条市",
    "city.kashiwazaki":         "新潟県柏崎市",
    "city.joetsu":              "新潟県上越市",
    "city.tsubame":             "新潟県燕市",
    # ===== 富山県（追加）=====
    "city.takaoka":             "富山県高岡市",
    # ===== 石川県（追加）=====
    "city.hakusan":             "石川県白山市",
    "city.komatsu":             "石川県小松市",
    "city.nanao":               "石川県七尾市",
    "city.nonoichi":            "石川県野々市市",
    # ===== 福井県（追加）=====
    "city.tsuruga":             "福井県敦賀市",
    "city.sabae":               "福井県鯖江市",
    # ===== 山梨県（追加）=====
    "city.fujiyoshida":         "山梨県富士吉田市", # city.fuji より長い→先に照合
    # ===== 長野県（追加）=====
    "city.ueda":                "長野県上田市",
    "city.iida":                "長野県飯田市",
    "city.saku":                "長野県佐久市",
    "city.suwa":                "長野県諏訪市",
    # ===== 岐阜県（追加）=====
    "city.kakamigahara":        "岐阜県各務原市",
    "city.ogaki":               "岐阜県大垣市",
    "city.tajimi":              "岐阜県多治見市",
    "city.hasima":              "岐阜県羽島市",
    # ===== 静岡県（追加）=====
    "city.fujinomiya":          "静岡県富士宮市",   # city.fuji より長い→先に照合
    "city.fuji":                "静岡県富士市",
    "city.numazu":              "静岡県沼津市",
    "city.iwata":               "静岡県磐田市",
    "city.yaizu":               "静岡県焼津市",
    "city.kakegawa":            "静岡県掛川市",
    "city.mishima":             "静岡県三島市",
    "city.fujieda":             "静岡県藤枝市",
    # ===== 愛知県（追加）=====
    "city.kitanagoya":          "愛知県北名古屋市",
    "city.kasugai":             "愛知県春日井市",   # 福岡県春日市（city.kasuga）より長い→先に照合
    "city.komaki":              "愛知県小牧市",
    "city.inazawa":             "愛知県稲沢市",
    "city.nagakute":            "愛知県長久手市",
    "city.anjo":                "愛知県安城市",
    "city.kariya":              "愛知県刈谷市",
    "city.nishio":              "愛知県西尾市",
    "city.obu":                 "愛知県大府市",
    "city.seto":                "愛知県瀬戸市",
    "city.toyoake":             "愛知県豊明市",
    "city.chiryu":              "愛知県知立市",
    "city.handa":               "愛知県半田市",
    "city.chita":               "愛知県知多市",
    "city.tokoname":            "愛知県常滑市",
    "city.hekinan":             "愛知県碧南市",
    "city.nisshin":             "愛知県日進市",
    # ===== 三重県（追加）=====
    "city.matsusaka":           "三重県松阪市",
    "city.suzuka":              "三重県鈴鹿市",
    "city.kuwana":              "三重県桑名市",
    "city.ise":                 "三重県伊勢市",     # city.isesaki（群馬県）より短い→後で照合
    # ===== 滋賀県（追加）=====
    "city.hikone":              "滋賀県彦根市",
    "city.nagahama":            "滋賀県長浜市",
    "city.kusatsu":             "滋賀県草津市",     # 群馬県草津町は town.kusatsu なので衝突なし
    "city.moriyama":            "滋賀県守山市",
    # ===== 京都府（追加）=====
    "city.nagaokakyo":          "京都府長岡京市",   # city.nagaoka（新潟県）より長い→先に照合
    "city.nagaokakyou":         "京都府長岡京市",   # 別ローマ字表記（nagaokakyo の代替）
    "city.maizuru":             "京都府舞鶴市",
    "city.uji":                 "京都府宇治市",
    "city.kameoka":             "京都府亀岡市",
    "city.joyo":                "京都府城陽市",
    "city.yawata":              "京都府八幡市",
    # ===== 大阪府（追加）=====
    "city.kawachinagano":       "大阪府河内長野市",
    "city.tondabayashi":        "大阪府富田林市",
    "city.shijonawate":         "大阪府四條畷市",
    "city.izumisano":           "大阪府泉佐野市",   # city.izumi より長い→先に照合
    "city.izumiotsu":           "大阪府泉大津市",   # city.izumi より長い→先に照合
    "city.neyagawa":            "大阪府寝屋川市",
    "city.habikino":            "大阪府羽曳野市",
    "city.moriguchi":           "大阪府守口市",
    "city.ibaraki":             "大阪府茨木市",     # 茨城県は pref.ibaraki、市としての ibaraki は大阪府のみ
    "city.yao":                 "大阪府八尾市",
    "city.kishiwada":           "大阪府岸和田市",
    "city.daito":               "大阪府大東市",
    "city.katano":              "大阪府交野市",
    "city.izumi":               "大阪府和泉市",     # city.izumisano/izumiotsu より短い→後で照合
    "city.matsubara":           "大阪府松原市",
    "city.settsu":              "大阪府摂津市",
    "city.kaizuka":             "大阪府貝塚市",
    "city.hannan":              "大阪府阪南市",
    "city.sennan":              "大阪府泉南市",
    # ===== 兵庫県（追加）=====
    "city.takarazuka":          "兵庫県宝塚市",
    "city.kakogawa":            "兵庫県加古川市",
    "city.itami":               "兵庫県伊丹市",
    "city.kawanishi":           "兵庫県川西市",
    "city.sanda":               "兵庫県三田市",
    "city.ashiya":              "兵庫県芦屋市",
    # ===== 奈良県（追加）=====
    "city.yamatotakada":        "奈良県大和高田市", # city.yamato（神奈川県大和市）より長い→先に照合
    "city.kashihara":           "奈良県橿原市",
    "city.tenri":               "奈良県天理市",
    "city.sakurai":             "奈良県桜井市",
    # ===== 岡山県（追加）=====
    "city.tamano":              "岡山県玉野市",     # city.tama（東京都多摩市）より長い→先に照合
    "city.tsuyama":             "岡山県津山市",
    # ===== 広島県（追加）=====
    "city.higashihiroshima":    "広島県東広島市",   # city.hiroshima より長い→先に照合
    "city.hatsukaichi":         "広島県廿日市市",
    "city.onomichi":            "広島県尾道市",
    "city.fuchu.hiroshima":     "広島県府中市",     # 東京都府中市（city.fuchu.tokyo）と区別
    "city.mihara":              "広島県三原市",
    # ===== 山口県（追加）=====
    "city.yamaguchi.lg":        "山口県山口市",     # pref.yamaguchi（山口県）と区別
    "city.shunan":              "山口県周南市",
    "city.iwakuni":             "山口県岩国市",
    "city.ube":                 "山口県宇部市",
    "city.hofu":                "山口県防府市",
    # ===== 徳島県（追加）=====
    "city.anan":                "徳島県阿南市",
    # ===== 香川県（追加）=====
    "city.marugame":            "香川県丸亀市",
    # ===== 愛媛県（追加）=====
    "city.imabari":             "愛媛県今治市",
    "city.niihama":             "愛媛県新居浜市",
    # ===== 高知県（追加）=====
    "city.nankoku":             "高知県南国市",
    # ===== 福岡県（追加）=====
    "city.chikushino":          "福岡県筑紫野市",
    "city.itoshima":            "福岡県糸島市",
    "city.munakata":            "福岡県宗像市",
    "city.fukutsu":             "福岡県福津市",
    "city.kasuga":              "福岡県春日市",     # city.kasugai（愛知県春日井市）より短い→後で照合
    "city.onojo":               "福岡県大野城市",
    "city.dazaifu":             "福岡県太宰府市",
    "city.iizuka":              "福岡県飯塚市",
    "city.nogata":              "福岡県直方市",
    "city.tagawa":              "福岡県田川市",
    # ===== 佐賀県（追加）=====
    "city.tosu":                "佐賀県鳥栖市",
    "city.karatsu":             "佐賀県唐津市",
    # ===== 熊本県（追加）=====
    "city.yatsushiro":          "熊本県八代市",
    "city.arao":                "熊本県荒尾市",
    # ===== 大分県（追加）=====
    "city.beppu":               "大分県別府市",
    "city.nakatsu":             "大分県中津市",
    # ===== 宮崎県（追加）=====
    "city.miyakonojo":          "宮崎県都城市",
    "city.nobeoka":             "宮崎県延岡市",
    # ===== 鹿児島県（追加）=====
    "city.satsumasendai":       "鹿児島県薩摩川内市",
    "city.kirishima":           "鹿児島県霧島市",
    "city.kanoya":              "鹿児島県鹿屋市",
    "city.amami":               "鹿児島県奄美市",
    # ===== 沖縄県（追加）=====
    "city.miyakojima":          "沖縄県宮古島市",   # city.miyako（岩手県宮古市）より長い→先に照合
    "city.uruma":               "沖縄県うるま市",
    "city.ginowan":             "沖縄県宜野湾市",
    "city.tomigusuku":          "沖縄県豊見城市",
    "city.okinawa.okinawa":     "沖縄県沖縄市",     # city.okinawa.okinawa.jp（旧地域型ドメイン）
    "city.urasoe":              "沖縄県浦添市",
    "city.itoman":              "沖縄県糸満市",
    "city.ishigaki":            "沖縄県石垣市",
    "city.nago":                "沖縄県名護市",     # city.nagoya（愛知県名古屋市）より短い→後で照合
}


def url_to_muni_name(url: str) -> str:
    """
    URLのドメインから自治体名（日本語）を推定する。

    照合順序:
      1. _URL_MUNI_MAP の既知パターン（長いキーを優先）
      2. 未知ドメインの場合は pref./city./town. などの部分を抽出してローマ字で返す
      3. それも取れなければドメイン全体を返す
    """
    domain = urlparse(url).netloc.lower()

    # 長いパターンを優先して照合（city.xxx より pref.xxx のように具体的なものが先）
    for pattern in sorted(_URL_MUNI_MAP.keys(), key=len, reverse=True):
        if pattern in domain:
            return _URL_MUNI_MAP[pattern]

    # 未知ドメイン：pref./city./town. などの意味のある部分を抽出
    m = re.search(r"((?:pref|city|town|village|vill|metro)\.[a-z]+)", domain)
    if m:
        logging.warning(f"未登録の自治体ドメイン: {domain} → {m.group(1)} として記録")
        return m.group(1)

    logging.warning(f"自治体名を特定できないURL: {url} → ドメインをそのまま使用")
    return domain


# -------------------------------------------------------
# 年度抽出・ファイル名生成ユーティリティ
# -------------------------------------------------------
def extract_year(text: str, url: str) -> str:
    """
    リンクテキストとURLから年度（西暦4桁）を抽出する。
    優先順位：
      1. 「XXXX年度」形式（西暦4桁）
      2. 「令和X年」形式 → 西暦に変換（令和1年=2019）
      3. 「RX」「rX」形式 → 西暦に変換
      4. URLに含まれる西暦4桁
    見つからなければ空文字を返す。
    """
    combined = text + " " + url

    # 西暦4桁 + 年度（例: 2025年度）
    m = re.search(r"(20[2-3]\d)年度", combined)
    if m:
        return m.group(1)

    # 令和X年（例: 令和7年度、令和７年度）
    m = re.search(r"令和\s*([0-9０-９]{1,2})\s*年", combined)
    if m:
        # 全角数字を半角に変換してから計算
        num_str = m.group(1).translate(str.maketrans("０１２３４５６７８９", "0123456789"))
        return str(2018 + int(num_str))

    # R + 数字（例: R7、R07、r6）
    m = re.search(r"\bR([0-9]{1,2})\b", combined, re.IGNORECASE)
    if m:
        return str(2018 + int(m.group(1)))

    # URLに含まれる西暦4桁（例: /2025/、2025nendo）
    m = re.search(r"(20[2-3]\d)", url)
    if m:
        return m.group(1)

    return ""


def classify_doc_type(text: str, url: str) -> str:
    """
    リンクテキストとURLから文書種別を判定する。

    優先順位:
      1. 「審査意見書」「審査意見」→ "審査意見書"
      2. 「内部統制評価報告書」「評価報告書」→ "内部統制評価報告書"
      3. 上記に該当しない場合 → "不明"
    """
    combined = text + " " + url
    if any(kw in combined for kw in ["審査意見書", "審査意見"]):
        return "審査意見書"
    if any(kw in combined for kw in ["内部統制評価報告書", "評価報告書"]):
        return "内部統制評価報告書"
    return "不明"


def make_safe_filename(name: str) -> str:
    """
    ファイル名に使用できない文字（スラッシュ・コロン等）を除去する。
    """
    return re.sub(r'[\\/:*?"<>|]', "", name).strip()


def build_dest_filename(muni_name: str, year: str, doc_type: str, used_names: set) -> str:
    """
    「{文書種別}_自治体名_年度.pdf」形式のファイル名を生成する。
    doc_type には "内部統制評価報告書" / "審査意見書" / "不明" を指定する。
    同名ファイルが既に使われている場合は末尾に連番を付与する。
    """
    safe_name = make_safe_filename(muni_name)
    year_part = year if year else "年度不明"
    base = f"{doc_type}_{safe_name}_{year_part}"

    filename = f"{base}.pdf"
    if filename not in used_names:
        return filename

    # 重複時は _2, _3, ... と連番を付ける
    i = 2
    while True:
        filename = f"{base}_{i}.pdf"
        if filename not in used_names:
            return filename
        i += 1

# -------------------------------------------------------
# ログ設定
# -------------------------------------------------------
def setup_logging():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[
            logging.FileHandler(LOG_FILE, encoding="utf-8"),
            logging.StreamHandler(),
        ],
    )


# -------------------------------------------------------
# HTTPユーティリティ
# -------------------------------------------------------
def fetch(url: str, session: requests.Session, is_pdf: bool = False) -> requests.Response | None:
    """URLを取得する。失敗時はNoneを返す。"""
    try:
        time.sleep(REQUEST_INTERVAL)
        resp = session.get(url, headers=HEADERS, timeout=TIMEOUT, stream=is_pdf)
        resp.raise_for_status()
        return resp
    except requests.RequestException as e:
        logging.warning(f"取得失敗: {url} — {e}")
        return None


def is_same_or_related_domain(url: str, base_domain: str) -> bool:
    """URLが総務省ドメインか自治体ドメインかを判定する。"""
    # 相対URLはすでに解決済みと想定
    try:
        parsed = urlparse(url)
        # .go.jp / .lg.jp / .ed.jp など政府・自治体ドメインを許容
        return parsed.scheme in ("http", "https")
    except Exception:
        return False


# -------------------------------------------------------
# 総務省トップページからリンクを抽出
# -------------------------------------------------------
def extract_municipality_links(html: str, base_url: str) -> list[dict]:
    """
    総務省ページのHTMLから各自治体へのリンクを抽出する。
    返値: [{"name": 自治体名, "url": URL}, ...]
    """
    soup = BeautifulSoup(html, "lxml")
    links = []
    seen_urls = set()

    # ページ内の全リンクを走査
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        text = a.get_text(strip=True)

        # 空・アンカーのみ・JavaScript リンクを除外
        if not href or href.startswith("#") or href.startswith("javascript:"):
            continue

        # 絶対URLに変換
        full_url = urljoin(base_url, href)

        # 総務省内の他ページは除外（ページ内容に自治体リンクが含まれると判断）
        # 自治体サイト（soumu.go.jp 以外、または別パス）のリンクを収集
        parsed = urlparse(full_url)
        if parsed.netloc == "www.soumu.go.jp":
            # 総務省内リンクはスキップ（起点ページ以外はリンク集ページの可能性もあるため除外）
            continue

        if full_url in seen_urls:
            continue
        seen_urls.add(full_url)

        links.append({"name": text, "url": full_url})

    logging.info(f"総務省ページから {len(links)} 件の外部リンクを抽出")
    return links


# -------------------------------------------------------
# 各自治体ページからPDFリンクを抽出
# -------------------------------------------------------
def find_pdf_links(html: str, page_url: str) -> list[dict]:
    """
    自治体ページのHTMLから内部統制評価報告書のPDFリンクを抽出する。
    返値: [{"text": リンクテキスト, "url": PDF URL}, ...]
    """
    soup = BeautifulSoup(html, "lxml")
    pdf_links = []
    seen_urls = set()

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        text = a.get_text(strip=True)

        if not href:
            continue

        full_url = urljoin(page_url, href)

        # PDF拡張子チェック
        is_pdf_url = href.lower().endswith(".pdf") or ".pdf" in href.lower()

        # キーワードチェック（URLまたはリンクテキストに含まれるか）
        combined = (href + " " + text).lower()
        has_keyword = any(kw.lower() in combined for kw in REPORT_KEYWORDS)

        if is_pdf_url and has_keyword:
            if full_url not in seen_urls:
                seen_urls.add(full_url)
                pdf_links.append({"text": text, "url": full_url})

    return pdf_links


def find_subpage_links(html: str, page_url: str) -> list[str]:
    """
    自治体ページから「内部統制」関連のサブページリンクを抽出する（1段階深掘り用）。
    """
    soup = BeautifulSoup(html, "lxml")
    sub_links = []
    seen = set()
    base_domain = urlparse(page_url).netloc

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        text = a.get_text(strip=True)

        if not href or href.startswith("#") or href.startswith("javascript:"):
            continue

        full_url = urljoin(page_url, href)
        parsed = urlparse(full_url)

        # 同じドメイン内のリンクのみ対象
        if parsed.netloc != base_domain:
            continue

        # PDF自体は除外（別処理）
        if full_url.lower().endswith(".pdf"):
            continue

        # キーワードが含まれるリンクテキストまたはURLを対象
        combined = (href + " " + text).lower()
        if any(kw.lower() in combined for kw in REPORT_KEYWORDS):
            if full_url not in seen:
                seen.add(full_url)
                sub_links.append(full_url)

    return sub_links


# -------------------------------------------------------
# PDFダウンロード
# -------------------------------------------------------
def download_pdf(
    url: str,
    session: requests.Session,
    dest_dir: str,
    dest_filename: str | None = None,
) -> str | None:
    """
    PDFをダウンロードして保存し、保存先パスを返す。失敗時はNone。
    dest_filename を指定した場合はそのファイル名で保存する。
    指定しない場合はURLのファイル名をそのまま使用する。
    """
    resp = fetch(url, session, is_pdf=True)
    if resp is None:
        return None

    # Content-Typeチェック
    ct = resp.headers.get("Content-Type", "")
    if "pdf" not in ct.lower() and not url.lower().endswith(".pdf"):
        logging.warning(f"PDFではない可能性: {url} (Content-Type: {ct})")

    # ファイル名を決定
    if dest_filename:
        filename = dest_filename
    else:
        filename = os.path.basename(urlparse(url).path)
        if not filename or not filename.lower().endswith(".pdf"):
            filename = re.sub(r"[^a-zA-Z0-9_\-]", "_", url[-60:]) + ".pdf"

    os.makedirs(dest_dir, exist_ok=True)
    dest_path = os.path.join(dest_dir, filename)

    with open(dest_path, "wb") as f:
        for chunk in resp.iter_content(chunk_size=8192):
            f.write(chunk)

    logging.info(f"保存: {dest_path}")
    return dest_path


# -------------------------------------------------------
# メタデータCSV書き込み
# -------------------------------------------------------
def write_metadata(
    csv_path: str,
    row: dict,
    write_header: bool = False,
):
    """
    メタデータを1行CSVに追記する。
    """
    fieldnames = ["自治体名", "リンクテキスト", "元URL", "取得日時", "保存先ファイル", "備考"]
    mode = "w" if write_header else "a"
    with open(csv_path, mode, newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if write_header:
            writer.writeheader()
        writer.writerow(row)


# -------------------------------------------------------
# メイン処理
# -------------------------------------------------------
def main():
    setup_logging()
    os.makedirs(PDF_DIR, exist_ok=True)

    # ---- New フォルダを毎回リセット（前回の新着PDFをクリア）----
    if os.path.exists(NEW_DIR):
        shutil.rmtree(NEW_DIR)
    os.makedirs(NEW_DIR, exist_ok=True)
    logging.info(f"New フォルダをリセットしました: {NEW_DIR}")

    # ---- 既存ファイルのセットを構築（スキップ判定用）----
    # PDF_DIR 直下のファイルのみを対象（New サブフォルダは除外）
    existing_files: set = {
        f for f in os.listdir(PDF_DIR)
        if f.lower().endswith(".pdf") and os.path.isfile(os.path.join(PDF_DIR, f))
    }
    logging.info(f"既存PDFファイル: {len(existing_files)} 件（スキップ対象）")

    # 今回のセッションで生成したファイル名の管理（重複回避用）
    used_names: set = set(existing_files)

    # CSVはヘッダーを書き込んで初期化（追記モードではなく毎回リセット）
    write_metadata(METADATA_CSV, {}, write_header=True)

    session = requests.Session()
    session.headers.update(HEADERS)

    # ---- Step 1: 総務省トップページを取得 ----
    logging.info(f"総務省ページを取得中: {BASE_URL}")
    resp = fetch(BASE_URL, session)
    if resp is None:
        logging.error("総務省ページの取得に失敗しました。終了します。")
        return

    resp.encoding = resp.apparent_encoding  # 文字コード自動判定
    municipality_links = extract_municipality_links(resp.text, BASE_URL)

    if not municipality_links:
        logging.warning("外部リンクが見つかりませんでした。ページ構造を確認してください。")
        # デバッグ用にHTMLを保存
        with open(os.path.join(OUTPUT_DIR, "soumu_page.html"), "w", encoding="utf-8") as f:
            f.write(resp.text)
        logging.info("HTMLを output/soumu_page.html に保存しました。構造を確認してください。")
        return

    total_pdfs = 0
    skipped_pdfs = 0

    # ---- Step 2: 各自治体ページを巡回 ----
    for muni in municipality_links:
        muni_url = muni["url"]
        # URLドメインから自治体名を推定（リンクテキストより信頼性が高い）
        muni_name = url_to_muni_name(muni_url)
        logging.info(f"--- 自治体ページ取得中: {muni_name} ({muni_url}) [元テキスト: {muni['name']}]")

        resp2 = fetch(muni_url, session)
        if resp2 is None:
            continue
        resp2.encoding = resp2.apparent_encoding

        # 直接PDFリンクを探す
        pdf_links = find_pdf_links(resp2.text, muni_url)

        # PDFが見つからなければ、内部統制関連サブページも探す（1段階深掘り）
        if not pdf_links:
            sub_links = find_subpage_links(resp2.text, muni_url)
            logging.info(f"  サブページ {len(sub_links)} 件を深掘り中...")
            for sub_url in sub_links:
                resp3 = fetch(sub_url, session)
                if resp3 is None:
                    continue
                resp3.encoding = resp3.apparent_encoding
                sub_pdfs = find_pdf_links(resp3.text, sub_url)
                pdf_links.extend(sub_pdfs)

        if not pdf_links:
            logging.info(f"  → PDFが見つかりませんでした: {muni_name}")
            continue

        # ---- Step 3: PDFをダウンロード ----
        for pdf in pdf_links:
            pdf_url = pdf["url"]
            pdf_text = pdf["text"]
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            # 年度と文書種別を抽出してファイル名を決定
            year = extract_year(pdf_text, pdf_url)
            doc_type = classify_doc_type(pdf_text, pdf_url)
            dest_filename = build_dest_filename(muni_name, year, doc_type, used_names)

            # 既存ファイルと一致する場合はスキップ
            if dest_filename in existing_files:
                logging.info(f"  → スキップ（取得済み）: {dest_filename}")
                skipped_pdfs += 1
                write_metadata(
                    METADATA_CSV,
                    {
                        "自治体名": muni_name,
                        "リンクテキスト": pdf_text,
                        "元URL": pdf_url,
                        "取得日時": now,
                        "保存先ファイル": os.path.join(PDF_DIR, dest_filename),
                        "備考": "スキップ（取得済み）",
                    },
                )
                continue

            # ダウンロード実行
            saved_path = download_pdf(pdf_url, session, PDF_DIR, dest_filename)
            note = "" if saved_path else "ダウンロード失敗"

            if saved_path:
                # 正常保存されたファイル名を管理セットに追加
                used_names.add(dest_filename)
                total_pdfs += 1
                # New フォルダにもコピー（今回の新着として記録）
                shutil.copy2(saved_path, os.path.join(NEW_DIR, dest_filename))
                logging.info(f"  → New フォルダにコピー: {dest_filename}")

            write_metadata(
                METADATA_CSV,
                {
                    "自治体名": muni_name,
                    "リンクテキスト": pdf_text,
                    "元URL": pdf_url,
                    "取得日時": now,
                    "保存先ファイル": saved_path or "",
                    "備考": note,
                },
            )

    logging.info(f"=== 完了: 新規 {total_pdfs} 件取得、{skipped_pdfs} 件スキップ ===")
    logging.info(f"全PDFフォルダ  : {PDF_DIR}")
    logging.info(f"新着PDFフォルダ: {NEW_DIR}  ← 今回の新規取得のみ")
    logging.info(f"メタデータ     : {METADATA_CSV}")


if __name__ == "__main__":
    main()
