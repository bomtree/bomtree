load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "c_package")

c_package(
    name = "perl",
    version = "5.40.0",
    license = "Artistic-1.0-Perl OR GPL-1.0-or-later",
    src = https_tarball(
        url = "https://www.cpan.org/src/5.0/perl-5.40.0.tar.xz",
        hash = "sha256:d5325300ad267624cb0b7d512cfdfcd74fa7fe00c455c5b51a6bd53e5e199ef9",
        strip_prefix = "perl-5.40.0",
    ),
    build_deps = ["//pkgs/g/gcc", "//pkgs/m/make"],
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "doc"],
    env = {"LC_ALL": "C"},
    build_cmd = "\n".join([
        'sed -i \'s/"") d_perl_lc_all_uses_name_value_pairs="\\$undef"/"") d_perl_lc_all_uses_name_value_pairs="\\$define"/\' Configure',
        './Configure -des -Dprefix=/usr -Dvendorprefix=/usr -Duseshrplib=false -Dman1dir=none -Dman3dir=none -Ui_crypt -Ud_crypt -Dlibs="-lm -ldl -lpthread -lc" -Dcf_time="Thu Jan  1 00:00:00 UTC 1970" -Dmyhostname=bomtree-build -Dmydomain=.local -Dcf_by=bomtree -Dcf_email=bomtree@localhost',
        'make -j"$(nproc)"',
        'make install DESTDIR="$OUT/out"',
        'sed -i "s/^ \\* Configuration time:.*/ * Configuration time: Thu Jan  1 00:00:00 UTC 1970/" "$OUT/out/usr/lib/perl5/5.40.0/x86_64-linux/CORE/config.h"',
        'sed -i -e "s/^## Configuration time:.*/## Configuration time: Thu Jan  1 00:00:00 UTC 1970/" -e "s/^cf_time=.*/cf_time=\x27Thu Jan  1 00:00:00 UTC 1970\x27/" "$OUT/out/usr/lib/perl5/5.40.0/x86_64-linux/Config_heavy.pl"',
        'for f in "$OUT/out/usr/bin/perlbug" "$OUT/out/usr/bin/perlthanks"; do [ -f "$f" ] && sed -i -e "s/^my \\$config_tag1 = .*/my \\$config_tag1 = \x275.40.0 - Thu Jan  1 00:00:00 UTC 1970\x27;/" -e "s/^my \\$patchlevel_date = .*/my \\$patchlevel_date = 0;/" "$f"; done',
    ]),
)
