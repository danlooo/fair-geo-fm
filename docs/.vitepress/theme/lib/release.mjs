// Whether a version name is a release tag (v0.7, v1.2.3) rather than main.
// Free of Vue and VitePress, so the config and the build scripts share it
// with the theme.
export const isRelease = (name) => /^v\d+(?:\.\d+)*$/.test(name ?? "");
