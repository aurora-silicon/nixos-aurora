# Which generations an install-grub.pl lists when the limit is four: runs its
# addProfile on six generations, with the running system at different places.
use strict;
use warnings;
use Cwd;
use File::Basename;
use File::Path qw(make_path);
use File::stat;
use File::Temp;
use POSIX;
my ($file) = @ARGV;
open(my $handle, '<', $file) or die "cannot read $file: $!\n";
my $text = do { local $/; <$handle> };
my ($code) = $text =~ /\n((?:my \$bootedSystem = .*?)?sub addProfile \{.*?\n\}\n)/s or die "$file has no addProfile\n";

my $dir = File::Temp::tempdir(CLEANUP => 1);
for my $n (1 .. 6) {
    make_path("$dir/store/$n/specialisation", "$dir/store/$n-other");
    symlink "$dir/store/$n-other", "$dir/store/$n/specialisation/other" or die $!;
    for my $system ("$dir/store/$n", "$dir/store/$n-other") {
        open(my $version, '>', "$system/nixos-version") or die $!;
    }
    symlink "$dir/store/$n", "$dir/system-$n-link" or die $!;
}
$code =~ s{/run/booted-system}{$dir/booted}g;
# File::stat's lstat is what the script calls.
$code = 'no warnings "redefine"; sub readFile { "version" }
    sub addGeneration { push @main::listed, $_[0] =~ /Configuration (\d+)/; }' . "\n$code";

my $failed = 0;
for (['', 4, '6 5 4 3'], ['5', 4, '6 5 4 3'], ['1', 4, '6 5 4 3 1'], ['2-other', 4, '6 5 4 3 2'],
     ['gone', 4, '6 5 4 3'], ['1', 0, '']) {
    my ($running, $limit, $wanted) = @$_;
    unlink "$dir/booted";
    symlink "$dir/store/$running", "$dir/booted" or die $! if $running ne '';
    our @listed = ();
    my $conf = '';
    my ($configurationLimit, $subEntryOptions) = ($limit, '');
    eval "$code\naddProfile('$dir/system', 'all'); 1" or die $@;
    my $result = "@listed" eq $wanted ? 'ok' : 'FAILED';
    $failed = 1 if $result eq 'FAILED';
    print "$result: running '$running', limit $limit: listed '@listed', expected '$wanted'\n";
}
exit $failed;
