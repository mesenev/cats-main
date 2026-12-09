use strict;
use warnings;

use File::Spec;
use FindBin;
use Test::More tests => 2;

use lib File::Spec->catdir($FindBin::Bin, '..');
use lib File::Spec->catdir($FindBin::Bin, '..', 'cats-problem');

use CATS::Problem::Text;
use CATS::Template;

local $CATS::Problem::Text::t = CATS::Template->new_dummy;
$CATS::Problem::Text::t->param(nonce => 'test-nonce');

is CATS::Problem::Text::_parse(q~<script>registerClicks();</script>~),
    q~<script nonce="test-nonce">registerClicks();</script>~,
    'statement script receives response nonce';
is CATS::Problem::Text::_parse(q~<script nonce="stale">registerClicks();</script>~),
    q~<script nonce="test-nonce">registerClicks();</script>~,
    'statement script cannot retain stale nonce';
