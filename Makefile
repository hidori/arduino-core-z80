# ローカル環境の設定（.env.example を参照）
-include .env

VENDOR   := Z80Core
ARCH     := z80
CORE_DIR := z80

# Windows 側のスケッチブックフォルダ（WSL のパス）。環境変数か .env の Z80CORE_SKETCHBOOK_DIR で指定する。
# 未指定なら自動検出する。
Z80CORE_SKETCHBOOK_DIR ?=

# ROM の置き場所。環境変数か .env の Z80CORE_ROM_DIR で指定する。
# 未指定なら、IDE でのビルドや「書き込み」と同じ既定の場所を使う（$(CORE_DIR)/tools/fetch-rc2014.sh を参照）。
Z80CORE_ROM_DIR ?=
export Z80CORE_ROM_DIR

.PHONY: deploy tools test

# テストに使う ROM と CP/M のシステムトラック（RC2014 の公式リポジトリから。
# ライセンスが明確でないためリポジトリには入れない）を ROM の置き場所に、
# デバッグに使う GDB（GPL-3.0）を $(CORE_DIR)/tools/deps に取得する。
# MAME・Python 3 は別途インストールしておく。
tools:
	$(CORE_DIR)/tools/fetch-rc2014.sh
	$(CORE_DIR)/tools/fetch-tools.sh gdb

# E2E テスト（Arduino CLI でビルドし、MAME の RC2014 上の CP/M で実行して出力を確かめる）。
# 特定のテストだけ実行する場合：make test TESTS="HelloWorld UserMain"
test:
	python3 scripts/test-cpm.py $(TESTS)

# Windows 側の hardware/$(VENDOR)/$(ARCH) を削除し、$(CORE_DIR)/ をコピーする。
# tools/deps（この環境の OS 用の GDB など）はコピーしない。Windows 用の GDB は、ビルドのときに取得される。
# tools/gdb と tools/roms（以前の版で GDB と ROM を置いていた場所。今は使わない）が残っていても、コピーしない。
deploy:
	@test -n "$(VENDOR)" -a -n "$(ARCH)" || { echo "error: VENDOR / ARCH が空です" >&2; exit 1; }
	@test -f "$(CORE_DIR)/platform.txt" || { echo "error: $(CORE_DIR)/platform.txt がありません" >&2; exit 1; }
	@set -e; \
	sketchbook='$(Z80CORE_SKETCHBOOK_DIR)'; \
	[ -n "$$sketchbook" ] || sketchbook=$$(scripts/win-sketchbook-dir.sh); \
	[ -d "$$sketchbook" ] || { echo "error: スケッチブックフォルダがありません: $$sketchbook" >&2; exit 1; }; \
	dest="$$sketchbook/hardware/$(VENDOR)/$(ARCH)"; \
	echo "deploy: $(CORE_DIR)/ -> $$dest"; \
	rm -rf "$$dest"; \
	mkdir -p "$$dest"; \
	cp -r "$(CORE_DIR)/." "$$dest/"; \
	rm -rf "$$dest/tools/deps" "$$dest/tools/gdb" "$$dest/tools/roms"
