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

# Windows 側の hardware/$(VENDOR)/$(ARCH) を削除し、CORE_FILES をコピーする。
# tools/deps（この環境の OS 用の GDB など）はコピーしない。Windows 用の GDB は、ビルドのときに取得される。
deploy:
	@test -n "$(VENDOR)" -a -n "$(ARCH)" || { echo "error: VENDOR / ARCH が空です" >&2; exit 1; }
	@set -e; \
	sketchbook='$(Z80CORE_SKETCHBOOK_DIR)'; \
	[ -n "$$sketchbook" ] || sketchbook=$$(extras/win-sketchbook-dir.sh); \
	[ -d "$$sketchbook" ] || { echo "error: スケッチブックフォルダがありません: $$sketchbook" >&2; exit 1; }; \
	dest="$$sketchbook/hardware/$(VENDOR)/$(ARCH)"; \
	[ ! "$$dest" -ef . ] || { echo "error: コピー先が、このリポジトリです: $$dest" >&2; exit 1; }; \
	echo "deploy: $$dest"; \
	rm -rf "$$dest"; \
	mkdir -p "$$dest"; \
	cp -R $(CORE_FILES) "$$dest/"; \
	rm -rf "$$dest/tools/deps"
