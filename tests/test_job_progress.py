from copy import deepcopy
import pytest
from yoho.domain import Transcript,Segment
from yoho.progress import completed_ranges,amounts,Estimate


def document():
    return Transcript('a.wav',[],resume_data={'duration':100,'windows':[[0,25],[25,50],[50,75],[75,100]],'completed':[0,2]})


def test_completed_ranges_preserve_holes_instead_of_using_last_timestamp():
    doc=document();doc.resume_data['until']=75
    assert completed_ranges(doc)==[[0,25],[50,75]]
    assert amounts(doc)==(100,50,100,50)


def test_resume_estimate_learns_only_new_work_in_this_run():
    now=[1000.0];doc=document();tracker=Estimate(doc,clock=lambda:now[0])
    assert tracker.remaining() is None
    now[0]+=50;doc.resume_data['completed'].append(1);tracker.observe(deepcopy(doc))
    assert tracker.remaining() is None
    # Split the final outstanding window so that two independent observations exist.
    doc.resume_data['windows']=[[0,25],[25,50],[50,75],[75,85],[85,100]]
    now[0]+=20;doc.resume_data['completed'].append(3);tracker.observe(deepcopy(doc))
    low,high=tracker.remaining()
    assert (low,high)==pytest.approx((37.5,52.5)) # Only 15 seconds remain, not 100.
    now[0]+=100
    assert tracker.remaining()[0]>low # A stall cannot leave an optimistic frozen ETA.


def test_known_silence_counts_as_coverage_not_as_measured_processing_speed():
    doc=document();doc.resume_data.update(completed=[0],silent_windows=[1,3])
    assert amounts(doc)==(100,75,50,25)
    assert completed_ranges(doc)==[[0,25]]


def test_model_finalization_does_not_claim_zero_seconds_remaining():
    doc=document();doc.resume_data['completed']=[0,1,2,3]
    tracker=Estimate(doc,clock=lambda:0)
    assert tracker.remaining() is None
