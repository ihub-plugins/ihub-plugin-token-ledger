BUNDLE := dist/token-ledger
IHUB_BIN ?= $(HOME)/.local/bin/ihub

.PHONY: build test vet install clean

build:
	mkdir -p $(BUNDLE)/panel
	cp manifest.json $(BUNDLE)/manifest.json
	cp icon.svg $(BUNDLE)/icon.svg
	cp -R panel/. $(BUNDLE)/panel/
	CGO_ENABLED=0 go build -ldflags "-s -w" -o $(BUNDLE)/token-ledger .

test:
	CGO_ENABLED=0 go test -race -count=1 ./...

vet:
	CGO_ENABLED=0 go vet ./...

install: build
	$(IHUB_BIN) plugin install --force $(CURDIR)/$(BUNDLE)

clean:
	rm -rf $(BUNDLE)
