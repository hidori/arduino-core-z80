# ローカル環境の設定（.env.example を参照）
-include .env

VENDOR   := Z80Core
ARCH     := z80

# Core のファイルとフォルダ（extras/build-package.py の CORE_FILES と同じ）と、手元の設定
CORE_FILES := LICENSE README.md boards.txt platform.txt cores libraries tools variants $(wildcard *.local.txt)

# Windows 側のスケッチブックフォルダ（WSL のパス）。環境変数か .env の Z80CORE_SKETCHBOOK_DIR で指定する。
# 未指定なら自動検出する。
Z80CORE_SKETCHBOOK_DIR ?=

# ROM の置き場所。環境変数か .env の Z80CORE_ROM_DIR で指定する。
# 未指定なら、IDE でのビルドや「書き込み」と同じ既定の場所を使う（tools/fetch-rc2014.sh を参照）。
Z80CORE_ROM_DIR ?=

# README.md の「設定」の環境変数は、.env に書いたものもスクリプトに渡す
export Z80CORE_ROM_DIR Z80CORE_MAME Z80CORE_PYTHON Z80CORE_GDB Z80CORE_SKETCHBOOK_DIR

.PHONY: deploy tools test

# MAME で使う ROM と CP/M のシステムトラック（RC2014 の公式リポジトリから。
# ライセンスが明確でないためリポジトリには入れない）を ROM の置き場所に、
# デバッグに使う GDB（GPL-3.0）を tools/deps に取得する。
# MAME・Python 3 は別途インストールしておく。
tools:
	tools/fetch-rc2014.sh
	tools/fetch-tools.sh gdb

# E2E テスト（ビルド、MAME の RC2014 上の CP/M での実行、書き込み、GDB でのデバッグ。extras/test-cpm.py を参照）。
# 一部の項目だけを確かめる場合：make test TESTS="実行/Large コマンドライン"
test:
	python3 extras/test-cpm.py $(TESTS)

# Windows 側の hardware/$(VENDOR)/$(ARCH) を、CORE_FILES のコピーに置き換える。
# IDE を開いたままでも、Core がない間や、一部だけがある間を作らないように、隣の隠しフォルダ（Arduino CLI は、
# . で始まるフォルダを読まない）にコピーしてから、名前を変えて入れ替える。
# Windows では、使用中のファイルがあるフォルダの名前を変えられない。少し待っても入れ替えられないときは、
# 前の Core を残して、エラーにする。
# tools/deps（この環境の OS 用の GDB など）はコピーしない。Windows 用の GDB は、ビルドのときに取得される。
deploy:
	@test -n "$(VENDOR)" -a -n "$(ARCH)" || { echo "error: VENDOR / ARCH が空です" >&2; exit 1; }
	@set -e; \
	sketchbook='$(Z80CORE_SKETCHBOOK_DIR)'; \
	[ -n "$$sketchbook" ] || sketchbook=$$(extras/win-sketchbook-dir.sh); \
	[ -d "$$sketchbook" ] || { echo "error: スケッチブックフォルダがありません: $$sketchbook" >&2; exit 1; }; \
	dest="$$sketchbook/hardware/$(VENDOR)/$(ARCH)"; \
	[ ! "$$dest" -ef . ] || { echo "error: コピー先が、このリポジトリです: $$dest" >&2; exit 1; }; \
	new="$$sketchbook/hardware/$(VENDOR)/.$(ARCH).new"; \
	old="$$sketchbook/hardware/$(VENDOR)/.$(ARCH).old"; \
	echo "deploy: $$dest"; \
	gone() { [ ! -e "$$1" ] && [ ! -L "$$1" ]; }; \
	busy() { \
		echo "       Arduino IDE と、IDE から起動した MAME を閉じてから、もう一度実行してください。" >&2; \
		exit 1; }; \
	if gone "$$dest" && ! gone "$$old"; then mv "$$old" "$$dest" || busy; fi; \
	rm -rf "$$new" "$$old" || { echo "error: 前回のコピーの残りを削除できません: $$new $$old" >&2; busy; }; \
	mkdir -p "$$new"; \
	cp -R $(CORE_FILES) "$$new/"; \
	rm -rf "$$new/tools/deps"; \
	move() { for i in 1 2 3 4; do mv "$$1" "$$2" 2>/dev/null && return; sleep 1; done; mv "$$1" "$$2"; }; \
	{ gone "$$dest" || move "$$dest" "$$old"; } && move "$$new" "$$dest" || { \
		if gone "$$dest" && ! gone "$$old"; then move "$$old" "$$dest" || true; fi; \
		rm -rf "$$new" || true; \
		echo "error: Core を置き換えられません。" >&2; \
		if ! gone "$$dest"; then echo "       前の Core は、そのまま残っています。" >&2; \
		elif ! gone "$$old"; then echo "       前の Core は $$old にあります。次の make deploy で元に戻します。" >&2; fi; \
		busy; }; \
	rm -rf "$$old" || echo "warning: Core は置き換えましたが、前の Core の一部を削除できません（使用中です）: $$old" >&2
