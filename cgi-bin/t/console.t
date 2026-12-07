use strict;
use warnings;

use File::Spec;
use FindBin;
use Test::More tests => 4;

use lib File::Spec->catdir($FindBin::Bin);
use lib File::Spec->catdir($FindBin::Bin, '..');
use lib File::Spec->catdir($FindBin::Bin, '..', 'cats-problem');

use CATS::Globals qw($t);
use CATS::ListView;
use CATS::Template;
use CATS::UI::Console;
use CATS::Web::Mockup;

CATS::Messages::init_mockup;
$t = CATS::Template->new_dummy;

sub make_lv {
    my ($p) = @_;
    CATS::ListView->new(
        web => CATS::Web::Mockup->new(%$p), name => 'console', url => 'localhost');
}

{
    local $CATS::UI::Console::is_root = 1;
    local $CATS::ListView::settings = { console => { search => 'state=OK' } };
    my $p = {};
    my $lv = make_lv($p);
    CATS::UI::Console::_default_contest_search($p, $lv);
    is $lv->settings->{search}, 'state=OK,contest_id=this', 'root restored search';
}

{
    local $CATS::UI::Console::is_root = 1;
    local $CATS::ListView::settings = { console => { search => 'contest_id=other' } };
    my $p = {};
    my $lv = make_lv($p);
    CATS::UI::Console::_default_contest_search($p, $lv);
    is $lv->settings->{search}, 'contest_id=other', 'root existing contest search';
}

{
    local $CATS::UI::Console::is_root = 1;
    local $CATS::ListView::settings = { console => { search => 'contest_id=this' } };
    my $p = { search => '' };
    my $lv = make_lv($p);
    CATS::UI::Console::_default_contest_search($p, $lv);
    is $lv->settings->{search}, '', 'root explicit whole-system search';
}

{
    local $CATS::UI::Console::is_root = 0;
    local $CATS::ListView::settings = { console => { search => '' } };
    my $p = {};
    my $lv = make_lv($p);
    CATS::UI::Console::_default_contest_search($p, $lv);
    is $lv->settings->{search}, '', 'non-root search unchanged';
}

1;
