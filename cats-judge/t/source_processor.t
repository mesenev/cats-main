use strict;
use warnings;

use File::Spec;
use File::Temp qw(tempdir);
use FindBin;
use Test::More tests => 11;

use lib File::Spec->catdir($FindBin::Bin, '..', 'lib');
use lib File::Spec->catdir($FindBin::Bin, '..', 'lib', 'cats-problem');

use CATS::FileUtil;
use CATS::Loggers;
use CATS::Spawner;
use CATS::Spawner::Const ':all';
use CATS::Judge::SourceProcessor;

{
    package TestConfig;

    sub DEs { $_[0]->{DEs} }
    sub compile { $_[0]->{compile} }
    sub rundir { $_[0]->{rundir} }
    sub sp_user { 'nobody' }
    sub sp_password { undef }
}

{
    package TestSpawner;

    use CATS::Spawner::Const ':all';

    sub new { bless { calls => [], reason => $_[1] // $TR_OK }, $_[0] }
    sub calls { $_[0]->{calls} }
    sub run_single {
        my ($self, $globals, @program) = @_;
        push @{$self->{calls}}, { globals => $globals, program => \@program };
        CATS::Spawner::ReportItem->new({
            errors => [], terminate_reason => $self->{reason}, exit_code => 0,
        });
    }
}

my $dir = tempdir(CLEANUP => 1);
my $cfg = bless {
    DEs => {
        503 => {
            id => 503,
            compile_precompile => 'precompile %full_name',
            compile => 'compile_one %full_name|compile_two %full_name',
        },
    },
    compile => { time_limit => 60 },
    rundir => $dir,
}, 'TestConfig';
my $sp = TestSpawner->new;
my $processor = CATS::Judge::SourceProcessor->new(
    cfg => $cfg,
    fu => CATS::FileUtil->new({ logger => CATS::Logger::Count->new }),
    log => CATS::Logger::Count->new,
    sp => $sp,
);

my $source_path = File::Spec->catfile($dir, 'solution.hs');
open my $source_file, '>', $source_path or die $!;
print {$source_file} "solution\n";
close $source_file;
chmod 0600, $source_path or die $!;
is $processor->compile({
    de_id => 503, name_parts => { full_name => 'solution.hs' },
}, {}), $cats::st_testing, 'compilation succeeds';

my $calls = $sp->calls;
is scalar @$calls, 3, 'precompile and both compile stages run';
is_deeply [ map $_->{program}->[0], @$calls ], [
    'precompile solution.hs', 'compile_one solution.hs', 'compile_two solution.hs',
], 'compilation commands';
is_deeply [ map $_->{globals}->{active_connections}, @$calls ], [ 0, 0, 0 ],
    'network is disabled for every compilation stage';
is_deeply [ map $_->{globals}->{env}->{CATS_SP_SANDBOX_SECCOMP}, @$calls ], [ 1, 1, 1 ],
    'seccomp is independent from the network policy';
is_deeply [ map $_->{globals}->{deadline}, @$calls ], [ 60, 60, 60 ],
    'compilation limits are preserved';
is_deeply [ map $_->{globals}->{user}->{name}, @$calls ], [ 'nobody', 'nobody', 'nobody' ],
    'every compilation stage uses the unprivileged user';
is((stat $source_path)[2] & 07777, 0600, 'precompile restores source permissions');

my $security_processor = CATS::Judge::SourceProcessor->new(
    cfg => $cfg,
    fu => CATS::FileUtil->new({ logger => CATS::Logger::Count->new }),
    log => CATS::Logger::Count->new,
    sp => TestSpawner->new($TR_SECURITY),
);
is $security_processor->compile({
    de_id => 503, name_parts => { full_name => 'solution.hs' },
}, {}), $cats::st_security_violation, 'seccomp denial becomes security violation';

my $network_sp = TestSpawner->new;
my $network_processor = CATS::Judge::SourceProcessor->new(
    cfg => $cfg,
    fu => CATS::FileUtil->new({ logger => CATS::Logger::Count->new }),
    log => CATS::Logger::Count->new,
    sp => $network_sp,
);
$network_processor->compile({
    de_id => 503, active_connections => 2, name_parts => { full_name => 'solution.hs' },
}, {});
is_deeply [ map $_->{globals}->{active_connections}, @{$network_sp->calls} ], [ 2, 2, 2 ],
    'source network allowance applies to every compilation stage';
my %limits = $processor->get_limits({ active_connections => 1 }, {});
is $limits{active_connections}, 1, 'source network allowance reaches run limits';
