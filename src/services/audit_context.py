class AuditContext:
    def __init__(self):
        self.pending_creates = []
        self.pending_deletes = []
    
    def add_create(self, instance):
        self.pending_creates.append(instance)
    
    def add_delete(self, instance):
        self.pending_deletes.append(instance)

        