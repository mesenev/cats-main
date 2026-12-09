use strict;
use warnings;

use File::Spec;
use File::Temp qw(tempdir);
use FindBin;
use Test::More tests => 4;

use lib File::Spec->catdir($FindBin::Bin, '..', 'lib');
use lib File::Spec->catdir($FindBin::Bin, '..', 'lib', 'cats-problem');

use CATS::SourceManager;

my $dir = tempdir(CLEANUP => 1);
my $path = File::Spec->catfile($dir, 'linter.py');
open my $source, '>', $path or die $!;
print {$source} "pass\n";
close $source;
CATS::SourceManager::save({
    guid => 'test.network', active_connections => 2,
}, $dir, $path);
my $enabled = CATS::SourceManager::load('test.network', $dir);
is $enabled->{active_connections}, 2, 'network allowance survives module serialization';
is $enabled->{path}, $path, 'source path survives module serialization';

CATS::SourceManager::save({ guid => 'test.legacy' }, $dir, $path);
my $legacy = CATS::SourceManager::load('test.legacy', $dir);
ok exists $legacy->{active_connections}, 'legacy module has the field';
ok !defined $legacy->{active_connections}, 'legacy module preserves the default';
