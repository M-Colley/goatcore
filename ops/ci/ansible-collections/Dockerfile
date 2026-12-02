# The Ansible collections CI jobs install, as one image this repository
# publishes (ops/ci/ansible-collections.sh build). The build context is the
# directory `ansible-galaxy collection download` wrote: one tarball per
# collection, dependencies included, and a requirements.yml that names them.
FROM scratch
COPY . /collections/
