from rest_framework import viewsets

from .models import Task
from .serializers import TaskSerializer


class TaskViewSet(viewsets.ModelViewSet):
    """List, create, read, update and delete tasks. Filter with ?done=true or ?done=false."""
    serializer_class = TaskSerializer

    def get_queryset(self):
        queryset = Task.objects.all()
        done = self.request.query_params.get("done")
        if done is not None:
            queryset = queryset.filter(done=done.strip().lower() in {"1", "true", "yes"})
        return queryset
