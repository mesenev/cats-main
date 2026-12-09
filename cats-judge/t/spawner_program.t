use strict;
use warnings;

use File::Spec;
use FindBin;
use Test::More tests => 2;

use lib File::Spec->catdir($FindBin::Bin, '..', 'lib');

use CATS::Spawner::Program;

my $program = CATS::Spawner::Program->new('program', [], {
    active_connections => 2,
    env => { CATS_SP_SANDBOX_SECCOMP => 1 },
    stdout => 'output.txt',
});
is_deeply [ $program->make_params ], [
    '-D={CATS_SP_SANDBOX_SECCOMP=1}',
    '-so=output.txt',
    '-active-connection-count=2',
], 'program network and environment options are serialized';
is_deeply [ CATS::Spawner::Program->new('program')->make_params ], [],
    'legacy program has no additional options';
