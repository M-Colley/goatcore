# SPDX-License-Identifier: Apache-2.0
# make install PSQL_ARGS="-h host -U postgres -d db"     make test IMAGE=<postgres+spock image>
.PHONY: install test
install:
	./install.sh $(PSQL_ARGS)
test:
	IMAGE=$(IMAGE) tests/run.sh
