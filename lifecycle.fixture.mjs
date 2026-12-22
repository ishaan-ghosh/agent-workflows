// Appended to the pinned test helper in a disposable checkout.
const home = os.homedir();
const codexHome = path.join(home, '.codex');
const lifecycle = new Lifecycle({
    repoRoot: process.cwd(), codexHome, userHome: home,
    localBin: path.join(home,'.local/bin'), dataHome: path.join(home,'.local/share/codex-setup'),
    toolchain: fakeToolchain()
});
const config = path.join(codexHome,'config.toml');
if (process.argv[2] === 'install') {
    await fs.mkdir(codexHome, {recursive:true});
    await fs.writeFile(config,'personal_fixture = true\n',{mode:0o600});
    await lifecycle.install();
    assert.equal(await lifecycle.doctor(),0);
} else {
    const original = await fs.readFile(config,'utf8');
    const launcher = path.join(home,'.local/bin/codex');
    const before = await fs.readFile(launcher);
    const skill = path.join(home,'.agents/skills/worktree-handoff/SKILL.md');
    await lifecycle.update({release:'candidate.json'});
    assert.equal(await lifecycle.doctor(),0);
    assert.deepEqual(await fs.readFile(launcher),before);
    const updated = await fs.readFile(config,'utf8');
    assert.match(updated,/personal_fixture\s*=\s*true/);
    assert.doesNotMatch(updated,/gpt-5\.6/);
    const routes = JSON.parse(await fs.readFile(process.argv[3],'utf8')).codex;
    assert.ok(updated.includes(`model = "${routes.parent}"`));
    for (const [role, tier] of Object.entries({reviewer:'review', final_reviewer:'gate',
            complex_worker:'complex', mechanical_worker:'worker', repo_explorer:'collection',
            web_researcher:'research',github_researcher:'research',audit_verifier:'gate'})) {
        const body = await fs.readFile(path.join(codexHome,'agents',role+'.toml'),'utf8');
        assert.equal(body.split('\n')[0],`model = "${routes[tier]}"`);
    }
    const helper = (await fs.readFile(skill,'utf8')).match(/"\$HOME(.*?handoff\.py)"/)[1];
    await fs.access(home+helper);
    await lifecycle.rollback();
    assert.equal(await lifecycle.doctor(),0);
    const restored = await fs.readFile(config,'utf8');
    assert.deepEqual(parseToml(restored),parseToml(original));
    assert.ok(restored.startsWith('personal_fixture = true\n'));
    await assert.rejects(fs.stat(skill),{code:'ENOENT'});
    await assert.rejects(fs.stat(path.join(codexHome,'agents/final_reviewer.toml')),{code:'ENOENT'});
    assert.deepEqual(await fs.readFile(launcher),before);
}
