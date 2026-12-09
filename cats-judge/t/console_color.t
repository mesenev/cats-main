use strict;
use warnings;

use File::Spec;
use FindBin;
use Test::More tests => 3;

BEGIN { $ENV{CLICOLOR} = 0; }

use lib File::Spec->catdir($FindBin::Bin, '..', 'lib');
use lib File::Spec->catdir($FindBin::Bin, '..', 'lib', 'cats-problem');

use CATS::ConsoleColor qw(colored);

is colored('installed', 'bold white'), 'installed', 'scalar text without color';
is scalar(colored([ 'bold white' ], 'in', 'stalled')), 'installed', 'scalar array style without color';
my @parts = colored([ 'bold white' ], 'in', 'stalled');
is_deeply \@parts, [ 'in', 'stalled' ], 'list array style without color';

1;
