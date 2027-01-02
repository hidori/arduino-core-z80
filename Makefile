# ローカル環境の設定（.env.example を参照）
-include .env

VENDOR   := Z80Core
ARCH     := z80
VERSION   = $(shell sed -n 's/^version=//p' platform.txt)

# Core のファイルとフォルダ（extras/build-package.py の CORE_FILES から、tools を除いたもの）と、手元の設定
CORE_FILES := LICENSE README.md boards.txt platform.txt cores libraries variants $(wildcard *.local.txt)
# tools/ のファイル。取得したもの（tools/deps と、取得の途中の tools/tmp-*）は除く
CORE_TOOLS := $(filter-out tools/deps tools/tmp-%,$(wildcard tools/*))

# Windows 側の Arduino15 フォルダ（WSL のパス）。環境変数か .env の Z80CORE_ARDUINO15_DIR で指定する。
# 未指定なら自動検出する。
Z80CORE_ARDUINO15_DIR ?=

# ROM の置き場所。環境変数か .env の Z80CORE_ROM_DIR で指定する。
# 未指定なら、IDE でのビルドや「書き込み」と同じ既定の場所を使う（tools/fetch-rc2014.sh を参照）。
Z80CORE_ROM_DIR ?=

# README.md の「設定」の環境変数は、.env に書いたものもスクリプトに渡す
export Z80CORE_ROM_DIR Z80CORE_MAME Z80CORE_PYTHON Z80CORE_GDB Z80CORE_ARDUINO15_DIR

.PHONY: deploy tools test

# MAME で使う ROM と CP/M のシステムトラック（RC2014 の公式リポジトリから。
# ライセンスが明確でないためリポジトリには入れない）を ROM の置き場所に、
# デバッグに使う GDB（GPL-3.0）を tools/deps に取得する。
# MAME・Python 3 は別途インストールしておく。
tools:
	tools/fetch-rc2014.sh
	tools/fetch-tools.sh gdb

# E2E テスト（ビルド、MAME の RC2014 上の CP/M での実行、書き込み、GDB でのデバッグ。extras/test-cpm.py を参照）。
# 一部の項目だけを確かめる場合：make test TESTS="run/Large command-line"
test:
	python3 extras/test-cpm.py $(TESTS)

# CORE_FILES と CORE_TOOLS を、Windows 側の Arduino15 の packages/$(VENDOR)/hardware/$(ARCH)/$(VERSION) にコピーする。
# ここは、ボードマネージャが Core を入れる場所。スケッチブックに入れると、Arduino IDE 2.3.11 の「デバッグの開始」は、
# IDE の「スケッチブックの場所」の設定を使わないので、その場所によっては Core を見つけられない。
# 前の Core（ほかの版も）と置き換え、前の make deploy がスケッチブックに入れた Core も消す（同じ版の Core が両方に
# あると、スケッチブックの古いほうでビルドされる）。リポジトリのクローンは消さずに、エラーにする。
# IDE を開いたままでも、Core がない間や、一部だけがある間を作らないように、隣の隠しフォルダ（Arduino CLI は、
# . で始まるフォルダを読まない）にコピーしてから、名前を変えて入れ替える。
# Windows では、使用中のファイルがあるフォルダの名前を変えられない。少し待っても入れ替えられないときは、
# 前の Core を残して、エラーにする。
# tools/deps（この環境の OS 用の GDB など）はコピーしない。大文字と小文字だけが違う名前のファイルがあり、Windows の
# フォルダにはコピーできない。Windows 用の GDB は、ビルドのときに取得される。
deploy:
	@test -n "$(VENDOR)" -a -n "$(ARCH)" -a -n "$(VERSION)" || { echo "error: VENDOR / ARCH / VERSION is empty" >&2; exit 1; }
	$(if $(Z80CORE_SKETCHBOOK_DIR),@echo "note: Z80CORE_SKETCHBOOK_DIR is not used (the Core goes to the Arduino15 folder instead of the sketchbook). You can remove it from .env or the environment.")
	@set -e; \
	data='$(Z80CORE_ARDUINO15_DIR)'; \
	copy=; \
	if [ -z "$$data" ]; then \
		data=$$(extras/win-arduino-dir.sh data); \
		copy=$$(extras/win-arduino-dir.sh user); \
		copy="$$copy/hardware/$(VENDOR)/$(ARCH)"; \
	fi; \
	[ -d "$$data" ] || { echo "error: the Arduino15 folder does not exist (starting Arduino IDE once creates it): $$data" >&2; exit 1; }; \
	dest="$$data/packages/$(VENDOR)/hardware/$(ARCH)"; \
	new="$$data/packages/$(VENDOR)/hardware/.$(ARCH).new"; \
	old="$$data/packages/$(VENDOR)/hardware/.$(ARCH).old"; \
	for d in "$$dest" "$$dest"/* "$${copy:-$$dest}"; do \
		if [ -e "$$d/.git" ] || [ "$$d" -ef . ]; then \
			echo "error: cannot copy the Core because a clone of the repository is there: $$d" >&2; \
			echo "       Move it to another place or delete it, and run this again." >&2; \
			exit 1; \
		fi; \
	done; \
	echo "deploy: $$dest/$(VERSION)"; \
	gone() { [ ! -e "$$1" ] && [ ! -L "$$1" ]; }; \
	busy() { \
		echo "       Close Arduino IDE and the MAME started from it, and run this again." >&2; \
		exit 1; }; \
	if gone "$$dest" && ! gone "$$old"; then mv "$$old" "$$dest" || busy; fi; \
	rm -rf "$$new" "$$old" || { echo "error: cannot delete what the previous copy left: $$new $$old" >&2; busy; }; \
	mkdir -p "$$new/$(VERSION)/tools"; \
	cp -R $(CORE_FILES) "$$new/$(VERSION)/"; \
	cp -R $(CORE_TOOLS) "$$new/$(VERSION)/tools/"; \
	move() { for i in 1 2 3 4; do mv "$$1" "$$2" 2>/dev/null && return; sleep 1; done; mv "$$1" "$$2"; }; \
	{ gone "$$dest" || move "$$dest" "$$old"; } && move "$$new" "$$dest" || { \
		if gone "$$dest" && ! gone "$$old"; then move "$$old" "$$dest" || true; fi; \
		rm -rf "$$new" || true; \
		echo "error: cannot replace the Core." >&2; \
		if ! gone "$$dest"; then echo "       The previous Core is still there." >&2; \
		elif ! gone "$$old"; then echo "       The previous Core is in $$old. The next make deploy puts it back." >&2; fi; \
		busy; }; \
	rm -rf "$$old" || echo "warning: the Core was replaced, but some files of the previous Core cannot be deleted (in use): $$old" >&2; \
	[ -n "$$copy" ] || exit 0; \
	old="$${copy%/*}/.$(ARCH).old"; \
	gone "$$copy" || { rm -rf "$$old" && move "$$copy" "$$old"; } || { \
		echo "error: the Core was copied, but the previous Core in the sketchbook cannot be deleted: $$copy" >&2; \
		busy; }; \
	rm -rf "$$old" || echo "warning: some files of the previous Core that was in the sketchbook cannot be deleted (in use): $$old" >&2
