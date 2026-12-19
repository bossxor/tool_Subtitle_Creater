"""여러 모듈에서 공유하는 예외. pipeline.py와 translate.py가 순환 임포트 없이 같이 쓸 수 있게 분리."""


class PipelineCancelled(Exception):
    """사용자가 취소를 요청해 처리를 중단했을 때 발생한다."""


class OutputCollisionError(ValueError):
    """서로 다른 입력 영상이 같은 출력 자막 파일을 지정한다."""
