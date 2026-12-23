import assert from "node:assert/strict";
import test from "node:test";
import { platformId } from "../../lib/release.mjs";

const linux = (distro, extra = {}) => platformId({ platform: "linux", arch: "x64", distro, glibc: "2.39", ...extra });

test("known systems keep the platform names recorded by earlier releases", async () => {
	assert.equal(await platformId({ platform: "darwin", arch: "arm64" }), "darwin-arm64");
	assert.equal(await linux({ ID: "ubuntu", VERSION_ID: "24.04" }), "ubuntu-24.04-amd64");
	assert.equal(await linux({ ID: "arch" }), "arch-amd64");
	assert.equal(await linux({ ID: "manjaro", ID_LIKE: "arch" }), "arch-amd64");
});

test("other x64 Linux distributions use the same downloads", async () => {
	for (const distro of [{ ID: "ubuntu", VERSION_ID: "26.04" }, { ID: "debian", VERSION_ID: "13" }, { ID: "fedora" }, {}]) {
		assert.equal(await linux(distro), "linux-x64");
	}
	assert.equal(await linux({ ID: "rhel" }, { glibc: "2.28" }), "linux-x64");
});

test("systems that cannot run the pinned Node are refused", async () => {
	await assert.rejects(linux({ ID: "alpine" }, { glibc: undefined }), /unsupported v1 platform: linux-x64 without glibc 2\.28/);
	await assert.rejects(linux({ ID: "centos" }, { glibc: "2.17" }), /without glibc 2\.28/);
	await assert.rejects(platformId({ platform: "linux", arch: "arm64" }), /unsupported v1 platform: linux-arm64/);
	await assert.rejects(platformId({ platform: "darwin", arch: "x64" }), /unsupported v1 platform: darwin-x64/);
});

test("this system is recognized without overrides", async () => {
	assert.match(await platformId(), /^(darwin-arm64|ubuntu-24\.04-amd64|arch-amd64|linux-x64)$/);
});
