// Run with node --expose-internals check_es5.js. Uses Node's bundled Acorn.
var fs = require("fs");
var path = require("path");
var acorn = require("internal/deps/acorn/acorn/dist/acorn");
var files = ["index.html", "wizard.html", "login.html", "setup.html"];
var failed = false;
files.forEach(function (file) {
  var html = fs.readFileSync(path.join(__dirname, file), "utf8");
  var re = /<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/gi, match, count = 0;
  while ((match = re.exec(html))) {
    count++;
    try { acorn.parse(match[1], {ecmaVersion: 5}); }
    catch (error) { failed = true; process.stderr.write(file + ": " + error.message + "\n"); }
  }
  process.stdout.write(file + ": " + count + " inline scripts checked\n");
});
if (failed) process.exitCode = 1;
