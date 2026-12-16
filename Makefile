# ローカル環境の設定（.env.example を参照）
-include .env

VENDOR   := Z80Core
ARCH     := z80
CORE_DIR := z80

# Windows 側のスケッチブックフォルダ（WSL のパス）。未指定なら自動検出する。
WIN_SKETCHBOOK ?=

# テスト用のツールと ROM の置き場所（.gitignore 済み。リポジトリでは管理しない）
TOOLS_DIR := $(CURDIR)/.tools
# .env で MAME_ROM_DIR を指定すれば、そちらを使う。
ifeq ($(MAME_ROM_DIR),)
MAME_ROM_DIR := $(TOOLS_DIR)/roms
endif
export MAME_ROM_DIR

.PHONY: deploy tools test

# テストに使う ROM（RomWBW、AGPL-3.0）を $(MAME_ROM_DIR) に取得する。
# MAME・chdman・cpmtools・Python 3 は別途インストールしておく。
tools:
	scripts/fetch-romwbw.sh "$(MAME_ROM_DIR)"

# E2E テスト（Arduino CLI でビルドし、MAME の RC2014 上の CP/M で実行して出力を確かめる）。
# 特定のテストだけ実行する場合：make test TESTS="HelloWorld UserMain"
test:
	python3 scripts/test-cpm.py $(TESTS)

# Windows 側の hardware/$(VENDOR)/$(ARCH) を削除し、$(CORE_DIR)/ をコピーする。
deploy:
	@test -n "$(VENDOR)" -a -n "$(ARCH)" || { echo "error: VENDOR / ARCH が空です" >&2; exit 1; }
	@test -f "$(CORE_DIR)/platform.txt" || { echo "error: $(CORE_DIR)/platform.txt がありません" >&2; exit 1; }
	@set -e; \
	sketchbook='$(WIN_SKETCHBOOK)'; \
	[ -n "$$sketchbook" ] || sketchbook=$$(scripts/win-sketchbook-dir.sh); \
	[ -d "$$sketchbook" ] || { echo "error: スケッチブックフォルダがありません: $$sketchbook" >&2; exit 1; }; \
	dest="$$sketchbook/hardware/$(VENDOR)/$(ARCH)"; \
	echo "deploy: $(CORE_DIR)/ -> $$dest"; \
	rm -rf "$$dest"; \
	mkdir -p "$$dest"; \
	cp -r "$(CORE_DIR)/." "$$dest/"
