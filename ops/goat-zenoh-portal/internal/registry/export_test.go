package registry

// InstallScriptThrough is InstallScript with the migrations up to and
// including version: a database it installs is behind this build.
func InstallScriptThrough(owner, login string, version int) (string, error) {
	var ms = Migrations[:0:0]
	for _, m := range Migrations {
		if m.Version <= version {
			ms = append(ms, m)
		}
	}
	return installScript(owner, login, "", ms, false)
}
